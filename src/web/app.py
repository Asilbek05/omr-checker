import hmac
import io
import json
import sqlite3
import zipfile
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_urlsafe
from xml.sax.saxutils import escape

import cv2
from flask import (
    Flask, Response, abort, flash, g, jsonify, redirect, render_template, request, session, url_for,
)

from .accounts import current_account, initialize_admin, install_accounts
from .grading import format_points, is_complete, max_points, parse_key
from .sheet import (
    MAX_PAGES, MAX_QUESTIONS, OPTIONS, VARIANTS, ScanError, ScannedPage, iter_pages, name_signature,
    overlay, same_handwriting, sheet_pdf,
)
from .store import (
    RESULT_COLUMNS, clean_text, connect, ensure_setting, evaluate, init_db, known_name, new_token,
    remember_name, test_keys,
)


MONTHS = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr",
          "noyabr", "dekabr")
COUNT_PRESETS = (10, 20, 25, 30, 40, 50, 90)
PUBLIC = {"static", "login", "recover", "reset_password"}


def create_app(data_dir, password=None, secret_key=None, secure_cookies=False, admin_email=None):
    app = Flask(__name__)
    app.config.update(
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_COOKIE_SECURE=secure_cookies,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=32 * 1024 * 1024,
    )
    data_dir = Path(data_dir)
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    database_path = data_dir / "omr.sqlite3"
    init_db(database_path)
    with closing(connect(database_path)) as connection:
        app.secret_key = secret_key or ensure_setting(connection, "session_key", 32)
        app.config["OMR_ADMIN_READY"] = initialize_admin(connection, password, admin_email)

    def db():
        if "db" not in g:
            g.db = connect(database_path)
        return g.db

    @app.teardown_appcontext
    def close_database(_error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    def wants_json():
        return request.accept_mimetypes.best == "application/json"

    @app.before_request
    def require_account_and_csrf():
        g.account = current_account(db) if request.endpoint != "static" else None
        g.is_admin = g.account is not None and g.account["id"] == 0
        if request.endpoint not in PUBLIC and g.account is None:
            if wants_json():
                return jsonify(error="Sessiya tugagan. Sahifani yangilang."), 401
            target = url_for("login", next=request.full_path.rstrip("?")) if request.method == "GET" else url_for("login")
            return redirect(target)
        if request.method == "POST":
            expected = session.get("csrf", "")
            token = request.form.get("csrf", "")
            if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
                abort(400, "Sahifa eskirgan. Uni yangilab, qayta urinib ko‘ring.")

    @app.context_processor
    def helpers():
        def csrf():
            if "csrf" not in session:
                session["csrf"] = token_urlsafe(24)
            return session["csrf"]

        return {"csrf": csrf, "points": format_points, "options": OPTIONS,
                "password_reset_enabled": app.config["PASSWORD_RESET_ENABLED"]}

    @app.template_filter("day")
    def day_filter(value):
        moment = datetime.fromisoformat(value) if isinstance(value, str) else value
        return f"{moment.day}-{MONTHS[moment.month - 1]}"

    @app.after_request
    def headers(response):
        if request.endpoint != "static" and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob: data:; media-src 'self' blob:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def show_error(error):
        messages = {
            400: error.description,
            403: "Bu amal uchun ruxsat yo‘q.",
            404: "Sahifa topilmadi.",
            413: "Fayl juda katta. Bitta yuklama 32 MB gacha.",
        }
        if wants_json():
            return jsonify(error=messages[error.code]), error.code
        return render_template("notice.html", message=messages[error.code]), error.code

    install_accounts(app, db)

    # ------------------------------------------------------------ helpers

    def owner():
        return g.account["id"]

    def own_test(test_id):
        test = db().execute("SELECT * FROM tests WHERE id = ? AND owner_id = ?", (test_id, owner())).fetchone()
        if test is None:
            abort(404)
        return test

    def own_result(result_id):
        result = db().execute(f"SELECT {RESULT_COLUMNS}, image_hash FROM results WHERE id = ?", (result_id,)).fetchone()
        if result is None:
            abort(404)
        return result, own_test(result["test_id"])

    def ordered_results(test):
        rows = db().execute(f"""
            SELECT {RESULT_COLUMNS}, image_hash FROM results WHERE test_id = ?
            ORDER BY number IS NULL, number, id
        """, (test["id"],)).fetchall()
        return [{**dict(row), **evaluate(test, row)} for row in rows]

    def summarize(items):
        grades = [item["grade"] for item in items if item["grade"]]
        percents = [grade.percent for grade in grades]
        return {
            "sheets": len(items),
            "review": sum(item["status"] == "review" for item in items),
            "graded": len(grades),
            "average": round(sum(percents) / len(percents)) if percents else None,
            "best": max(grades, key=lambda grade: grade.points) if grades else None,
        }

    def analysis(test, items):
        keys = test_keys(test)
        blocks = []
        for label in test["variants"]:
            graded = [item for item in items if item["grade"] and item["variant"] == label]
            if not graded:
                continue
            key = keys[label]
            cells = []
            for index, correct in enumerate(key):
                right = sum(item["answers"][index] == correct for item in graded)
                cells.append((index + 1, round(100 * right / len(graded))))
            blocks.append({"label": label, "cells": cells, "count": len(graded),
                           "hardest": sorted(cells, key=lambda cell: cell[1])[:5]})
        return blocks

    def test_context(test):
        items = ordered_results(test)
        numbers = Counter(item["number"] for item in items if item["number"] is not None)
        for item in items:
            item["repeated"] = item["number"] is not None and numbers[item["number"]] > 1
        keys = test_keys(test)
        return {
            "test": test, "items": items, "stats": summarize(items), "analysis": analysis(test, items),
            "missing_keys": [label for label in test["variants"] if not is_complete(keys.get(label, ""), test["question_count"])],
            "max_score": max_points(test["question_count"], test["scoring"]),
        }

    def now():
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ------------------------------------------------------------ pages

    @app.get("/")
    def home():
        tests = db().execute("SELECT * FROM tests WHERE owner_id = ? ORDER BY id DESC", (owner(),)).fetchall()
        rows = db().execute("""
            SELECT r.test_id, r.variant, r.answers FROM results r JOIN tests t ON t.id = r.test_id
            WHERE t.owner_id = ?
        """, (owner(),)).fetchall()
        by_test = {}
        for row in rows:
            by_test.setdefault(row["test_id"], []).append(row)
        cards = []
        for test in tests:
            items = [{**dict(row), **evaluate(test, row)} for row in by_test.get(test["id"], [])]
            cards.append({"test": test, "stats": summarize(items)})
        return render_template("home.html", cards=cards)

    @app.get("/skanerlash")
    def scan_page():
        return render_template("scan.html")

    def read_test_form(test=None, locked=False):
        form = request.form
        title = clean_text(form.get("title"), "Test nomi", 0, 80)
        if not title:
            moment = datetime.now()
            title = f"Test · {moment.day}-{MONTHS[moment.month - 1]}"
        class_name = clean_text(form.get("class_name"), "Sinf nomi", 0, 40)
        if locked:
            count, variants = test["question_count"], test["variants"]
        else:
            count = form.get("count", type=int)
            if count is None or not 1 <= count <= MAX_QUESTIONS:
                raise ValueError(f"Savollar soni 1 dan {MAX_QUESTIONS} gacha bo‘lsin.")
            variants = VARIANTS[:min(4, max(1, form.get("variants", 1, type=int)))]
        scoring = "dtm" if count == 90 and form.get("dtm") else "simple"
        keys = {}
        for label in variants:
            try:
                keys[label] = parse_key(form.get(f"key_{label}", ""), count)
            except ValueError as error:
                raise ValueError(f"{label} variant kaliti: {error}" if len(variants) > 1 else str(error)) from error
        return {"title": title, "class_name": class_name, "question_count": count, "variants": variants,
                "scoring": scoring, "keys": keys}

    def class_suggestions():
        return [row[0] for row in db().execute("""
            SELECT class_name FROM tests WHERE owner_id = ? AND class_name != ''
            GROUP BY class_name ORDER BY max(id) DESC LIMIT 12
        """, (owner(),))]

    def form_page(test, values, locked, status=200):
        return render_template("test_form.html", test=test, values=values, locked=locked,
                               presets=COUNT_PRESETS, classes=class_suggestions()), status

    @app.route("/test/yangi", methods=["GET", "POST"])
    def new_test():
        if request.method == "POST":
            try:
                values = read_test_form()
            except ValueError as error:
                flash(str(error), "error")
                return form_page(None, request.form, False, 400)
            with db() as connection:
                for _ in range(5):
                    try:
                        test_id = connection.execute("""
                            INSERT INTO tests(owner_id, token, title, class_name, question_count, variants, keys, scoring, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (owner(), new_token(), values["title"], values["class_name"], values["question_count"],
                              values["variants"], json.dumps(values["keys"]), values["scoring"], now())).lastrowid
                        break
                    except sqlite3.IntegrityError:
                        continue
            return redirect(url_for("test_page", test_id=test_id, yangi=1), 303)
        copy = request.args.get("nusxa", type=int)
        values = {"count": 30, "variants": 1}
        if copy:
            source = own_test(copy)
            values = {"title": source["title"], "class_name": "", "count": source["question_count"],
                      "variants": len(source["variants"]), "dtm": source["scoring"] == "dtm",
                      **{f"key_{label}": key for label, key in test_keys(source).items()}}
        return form_page(None, values, False)

    @app.route("/test/<int:test_id>/tahrir", methods=["GET", "POST"])
    def edit_test(test_id):
        test = own_test(test_id)
        locked = db().execute("SELECT 1 FROM results WHERE test_id = ? LIMIT 1", (test_id,)).fetchone() is not None
        if request.method == "POST":
            try:
                values = read_test_form(test, locked)
            except ValueError as error:
                flash(str(error), "error")
                return form_page(test, request.form, locked, 400)
            with db() as connection:
                connection.execute("""
                    UPDATE tests SET title = ?, class_name = ?, question_count = ?, variants = ?, keys = ?, scoring = ?
                    WHERE id = ? AND owner_id = ?
                """, (values["title"], values["class_name"], values["question_count"], values["variants"],
                      json.dumps(values["keys"]), values["scoring"], test_id, owner()))
            flash("Saqlandi.", "success")
            return redirect(url_for("test_page", test_id=test_id), 303)
        values = {"title": test["title"], "class_name": test["class_name"], "count": test["question_count"],
                  "variants": len(test["variants"]), "dtm": test["scoring"] == "dtm",
                  **{f"key_{label}": key for label, key in test_keys(test).items()}}
        return form_page(test, values, locked)

    @app.post("/test/<int:test_id>/ochirish")
    def delete_test(test_id):
        test = own_test(test_id)
        with db() as connection:
            connection.execute("DELETE FROM results WHERE test_id = ?", (test_id,))
            connection.execute("DELETE FROM tests WHERE id = ?", (test_id,))
        flash(f"«{test['title']}» o‘chirildi.", "success")
        return redirect(url_for("home"), 303)

    @app.get("/test/<int:test_id>")
    def test_page(test_id):
        return render_template("test.html", fresh=bool(request.args.get("yangi")), **test_context(own_test(test_id)))

    @app.get("/test/<int:test_id>/natijalar")
    def results_fragment(test_id):
        return render_template("_results.html", **test_context(own_test(test_id)))

    @app.get("/test/<int:test_id>/blanka.pdf")
    def sheet(test_id):
        test = own_test(test_id)
        meta = " · ".join(part for part in (
            test["class_name"], f"{test['question_count']} savol",
            datetime.fromisoformat(test["created_at"]).strftime("%d.%m.%Y"),
        ) if part)
        data = sheet_pdf(test["title"], meta, test["question_count"], test["variants"], test["token"])
        return Response(data, mimetype="application/pdf", headers={
            "Content-Disposition": f'inline; filename="blanka-{test_id}.pdf"',
        })

    # ------------------------------------------------------------ scanning

    def find_same_sheet(connection, test, number, variant, answers, name_image):
        """Bir varaqni qayta skanerlash: raqam, variant, javoblar va qo‘lyozma mos kelsa."""
        signature = None
        for row in connection.execute("""
            SELECT id, answers, variant, name_image, checked FROM results
            WHERE test_id = ? AND number IS ? AND variant IS ?
        """, (test["id"], number, variant)):
            pairs = [(a, b) for a, b in zip(row["answers"], answers) if a != "?" and b != "?"]
            if not pairs or sum(a == b for a, b in pairs) / len(pairs) < 0.95:
                continue
            signature = signature if signature is not None else name_signature(name_image)
            if same_handwriting(name_signature(row["name_image"]), signature):
                return row
        return None

    def scan_item(test, result, status=None):
        verdict = evaluate(test, result)
        grade = verdict["grade"]
        state = verdict["status"]
        unclear = result["answers"].count("?")
        message = {
            "ok": f"{format_points(grade.points)} / {format_points(grade.max_points)} ball" if grade else "",
            "review": "Variant belgilanmagan" if result["variant"] is None else f"{unclear} ta javobni tekshiring",
            "nokey": "Kalit kiritilmagan",
        }[state]
        if status == "duplicate":
            message = "Bu surat avval yuklangan"
        elif status == "updated":
            message = f"Yangilandi · {message}"
        name = result["name"] or (f"№{result['number']}" if result["number"] else "")
        return {
            "status": status or state, "state": state, "message": message,
            "test": {"id": test["id"], "title": test["title"], "url": url_for("test_page", test_id=test["id"])},
            "result": {
                "id": result["id"], "url": url_for("result_page", result_id=result["id"]), "name": name,
                "number": result["number"], "percent": grade.percent if grade else None,
                "name_image": url_for("name_image", result_id=result["id"], v=(result["image_hash"] or "")[:8]),
            },
        }

    def scan_one(image, image_hash, expected_id):
        try:
            page = ScannedPage(image)
        except ScanError as error:
            return {"status": "error", "message": str(error)}
        except cv2.error:
            return {"status": "error", "message": "Surat o‘qilmadi. Qayta suratga oling."}
        test = None
        if page.token:
            test = db().execute("SELECT * FROM tests WHERE token = ? AND owner_id = ?", (page.token, owner())).fetchone()
            if test is None:
                return {"status": "error", "message": "Bu varaq sizning testlaringizga tegishli emas."}
        elif expected_id:
            test = db().execute("SELECT * FROM tests WHERE id = ? AND owner_id = ?", (expected_id, owner())).fetchone()
        if test is None:
            return {"status": "error", "message": "QR-kod o‘qilmadi. Varaqni yorug‘da, yaqinroqdan suratga oling."}

        answers = page.answers(test["question_count"])
        variant = page.variant(test["variants"])
        number = page.number()
        name_image, sheet_image = page.name_jpeg(), page.sheet_jpeg()
        status = None
        with db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            duplicate = connection.execute("SELECT id FROM results WHERE test_id = ? AND image_hash = ?",
                                           (test["id"], image_hash)).fetchone()
            if duplicate:
                result_id, status = duplicate["id"], "duplicate"
            else:
                same = find_same_sheet(connection, test, number, variant, answers, name_image)
                if same:
                    if same["checked"]:
                        answers = "".join(new if new != "?" else old for new, old in zip(answers, same["answers"]))
                    connection.execute("""
                        UPDATE results SET answers = ?, name_image = ?, sheet_image = ?, image_hash = ? WHERE id = ?
                    """, (answers, name_image, sheet_image, image_hash, same["id"]))
                    result_id, status = same["id"], "updated"
                else:
                    name = known_name(connection, owner(), test["class_name"], number)
                    result_id = connection.execute("""
                        INSERT INTO results(test_id, number, name, variant, answers, name_image, sheet_image, image_hash, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (test["id"], number, name, variant, answers, name_image, sheet_image, image_hash, now())).lastrowid
        result = db().execute(f"SELECT {RESULT_COLUMNS}, image_hash FROM results WHERE id = ?", (result_id,)).fetchone()
        return scan_item(test, result, status)

    @app.post("/skan")
    def scan():
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return jsonify(error="Fayl tanlanmadi."), 400
        data = upload.read()
        digest = sha256(data).hexdigest()[:32]
        expected = request.form.get("test", type=int)
        items = []
        try:
            for page_number, image in enumerate(iter_pages(data), 1):
                if page_number > MAX_PAGES:
                    break
                items.append(scan_one(image, f"{digest}:{page_number}", expected))
        except ScanError as error:
            items.append({"status": "error", "message": str(error)})
        return jsonify(items=items)

    @app.post("/kalit-skan")
    def scan_key():
        count = request.form.get("count", type=int)
        upload = request.files.get("file")
        if not count or not 1 <= count <= MAX_QUESTIONS or upload is None:
            return jsonify(error="Savollar sonini tanlab, rasm yuklang."), 400
        try:
            image = next(iter_pages(upload.read()))
            page = ScannedPage(image)
        except ScanError as error:
            return jsonify(error=str(error)), 422
        except cv2.error:
            return jsonify(error="Surat o‘qilmadi. Qayta suratga oling."), 422
        if page.token:
            source = db().execute("SELECT question_count FROM tests WHERE token = ? AND owner_id = ?",
                                  (page.token, owner())).fetchone()
            if source and source["question_count"] != count:
                return jsonify(error=f"Bu blanka {source['question_count']} savollik. Shu sonni tanlang."), 422
        answers = page.answers(count)
        return jsonify(key=answers.replace("*", "-").replace("?", "-"),
                       unclear=sum(answer in "?*" for answer in answers))

    # ------------------------------------------------------------ results

    def neighbours(test, result_id):
        ids = [item["id"] for item in ordered_results(test)]
        index = ids.index(result_id)
        return (ids[index - 1] if index > 0 else None, ids[index + 1] if index + 1 < len(ids) else None)

    @app.route("/natija/<int:result_id>", methods=["GET", "POST"])
    def result_page(result_id):
        result, test = own_result(result_id)
        count = test["question_count"]
        if request.method == "POST":
            try:
                name = clean_text(request.form.get("name"), "Ism", 0, 80)
                raw_number = request.form.get("number", "").strip()
                if raw_number and not (raw_number.isdigit() and 1 <= int(raw_number) <= 99):
                    raise ValueError("Jurnal raqami 1–99 oralig‘idagi son bo‘lsin.")
                number = int(raw_number) if raw_number else None
                variant = request.form.get("variant") or None
                if len(test["variants"]) == 1:
                    variant = test["variants"]
                elif variant not in tuple(test["variants"]):
                    variant = None
                answers = "".join((request.form.get(f"q{index + 1}") or current).upper()[:1]
                                  for index, current in enumerate(result["answers"]))
                if len(answers) != count or any(answer not in "ABCD-?*" for answer in answers):
                    raise ValueError("Javoblarni qayta belgilang.")
            except ValueError as error:
                flash(str(error), "error")
                return redirect(url_for("result_page", result_id=result_id), 303)
            with db() as connection:
                connection.execute("""
                    UPDATE results SET name = ?, number = ?, variant = ?, answers = ?, checked = 1 WHERE id = ?
                """, (name, number, variant, answers, result_id))
                if name and number is not None:
                    remember_name(connection, owner(), test["class_name"], number, name)
            pending = [item["id"] for item in ordered_results(test) if item["status"] == "review" and item["id"] != result_id]
            if request.form.get("next") and pending:
                return redirect(url_for("result_page", result_id=pending[0]), 303)
            flash("Saqlandi.", "success")
            return redirect(url_for("test_page", test_id=test["id"], _anchor=f"r{result_id}"), 303)
        verdict = evaluate(test, result)
        keys = test_keys(test)
        previous, following = neighbours(test, result_id)
        pending = sum(item["status"] == "review" and item["id"] != result_id for item in ordered_results(test))
        return render_template(
            "result.html", test=test, result=result, verdict=verdict, keys=keys, previous=previous,
            following=following, pending=pending, max_score=max_points(count, test["scoring"]),
            weights_dtm=test["scoring"] == "dtm",
        )

    @app.post("/natija/<int:result_id>/ochirish")
    def delete_result(result_id):
        result, test = own_result(result_id)
        with db() as connection:
            connection.execute("DELETE FROM results WHERE id = ?", (result_id,))
        flash("Varaq o‘chirildi.", "success")
        return redirect(url_for("test_page", test_id=test["id"], _anchor="natijalar"), 303)

    @app.get("/natija/<int:result_id>/ism.jpg")
    def name_image(result_id):
        own_result(result_id)
        row = db().execute("SELECT name_image FROM results WHERE id = ?", (result_id,)).fetchone()
        if row["name_image"] is None:
            abort(404)
        return Response(row["name_image"], mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/natija/<int:result_id>/varaq.jpg")
    def sheet_image(result_id):
        result, test = own_result(result_id)
        row = db().execute("SELECT sheet_image FROM results WHERE id = ?", (result_id,)).fetchone()
        if row["sheet_image"] is None:
            abort(404)
        key = evaluate(test, result)["key"] or test_keys(test).get(result["variant"] or "", "")
        image = overlay(row["sheet_image"], test["question_count"], result["answers"], key,
                        test["variants"], result["variant"])
        return Response(image, mimetype="image/jpeg")

    @app.get("/test/<int:test_id>/natijalar.xlsx")
    def export(test_id):
        test = own_test(test_id)
        count = test["question_count"]
        header = ["№", "Ism", "Variant", "To‘g‘ri", "Xato", "Bo‘sh", "Ball", "Foiz", "Holat"] + [str(n) for n in range(1, count + 1)]
        rows = [header]
        labels = {"ok": "Baholandi", "review": "Tekshirish kerak", "nokey": "Kalit yo‘q"}
        for item in ordered_results(test):
            grade = item["grade"]
            rows.append([
                item["number"] or "", item["name"], item["variant"] or "",
                grade.correct if grade else "", grade.wrong if grade else "", grade.blank if grade else "",
                grade.points / 10 if grade else "", grade.percent if grade else "", labels[item["status"]],
                *[answer if answer in OPTIONS else "" for answer in item["answers"]],
            ])
        filename = f"natijalar-{test_id}.xlsx"
        return Response(xlsx(rows, test["title"][:31]), headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        }, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    return app


def xlsx(rows, sheet_name):
    """Kutubxonasiz eng sodda .xlsx fayl."""
    def column(index):
        name = ""
        index += 1
        while index:
            index, remainder = divmod(index - 1, 26)
            name = chr(65 + remainder) + name
        return name

    def cell(reference, value, style):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{reference}" s="{style}"><v>{value}</v></c>'
        if value == "":
            return ""
        return f'<c r="{reference}" s="{style}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'

    body = "".join(
        f'<row r="{r + 1}">' + "".join(cell(f"{column(c)}{r + 1}", value, 1 if r == 0 else 0)
                                        for c, value in enumerate(row)) + "</row>"
        for r, row in enumerate(rows)
    )
    widths = '<col min="1" max="1" width="6"/><col min="2" max="2" width="28"/><col min="3" max="9" width="10"/>'
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" state="frozen"/></sheetView></sheetViews>'
        f'<cols>{widths}</cols><sheetData>{body}</sheetData></worksheet>'
    )
    safe_name = escape("".join(ch for ch in sheet_name if ch not in '[]:*?/\\') or "Natijalar")
    files = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>'
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{safe_name}" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>'
        ),
        "xl/styles.xml": (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '</styleSheet>'
        ),
        "xl/worksheets/sheet1.xml": sheet,
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()
