import csv
import hmac
import io
import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from hashlib import sha256
from itertools import zip_longest
from pathlib import Path
from secrets import token_hex, token_urlsafe

import cv2
import pymupdf
from flask import (
    Flask, Response, abort, flash, g, redirect, render_template, request, session, url_for,
)
from werkzeug.security import generate_password_hash

from .accounts import ADMIN_ID, checked_email, current_account, initialize_admin, install_accounts, validate_password
from .paper import (
    MAX_PAGES, OPTIONS, QUESTION_PDF_LIMIT, ScanError, align_page, check_question_pdf,
    iter_images, make_blanks, questions_supported, read_answers, read_sheet_id, score, weights,
)
from .store import (
    MAX_STUDENTS, PAPERS, checked_title, connect, create_exam, ensure_setting, init_db,
    insert_exam, parse_key, parse_roster, parse_variants, save_scan,
)


def create_app(data_dir, password=None, secret_key=None, secure_cookies=False, admin_email=None):
    app = Flask(__name__)
    app.config.update(
        PERMANENT_SESSION_LIFETIME=timedelta(days=14),
        SESSION_COOKIE_SECURE=secure_cookies,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=32 * 1024 * 1024,
        MAX_FORM_MEMORY_SIZE=256 * 1024,
        MAX_FORM_PARTS=3 * MAX_STUDENTS + 8,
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

    @app.before_request
    def require_teacher_and_csrf():
        g.account = current_account(db) if request.endpoint != "static" else None
        g.is_admin = g.account is not None and g.account["id"] == ADMIN_ID
        public_pages = {"static", "home", "login", "register", "recover", "reset_password", "student_result"}
        if request.endpoint not in public_pages and g.account is None:
            return redirect(url_for("login", next=request.path) if request.method == "GET" else url_for("login"))
        if request.method == "POST" and request.endpoint != "register":
            expected = session.get("csrf", "")
            token = request.form.get("csrf", "")
            if not expected or not hmac.compare_digest(expected.encode(), token.encode()):
                abort(400, "Sahifani yangilang va qayta urinib ko‘ring.")

    @app.context_processor
    def shared_helpers():
        def csrf():
            if "csrf" not in session:
                session["csrf"] = token_urlsafe(24)
            return session["csrf"]

        return {
            "csrf": csrf, "points": format_points, "options": OPTIONS,
            "password_reset_enabled": app.config["PASSWORD_RESET_ENABLED"],
        }

    @app.after_request
    def headers(response):
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    def show_error(error):
        messages = {
            400: error.description,
            403: "Bu amal uchun ruxsatingiz yo‘q.",
            404: "Sahifa topilmadi yoki natija hali e’lon qilinmagan.",
            413: "Yuklama sig‘imi oshib ketdi. Fayl uchun chegara 32 MB.",
        }
        return render_template("notice.html", message=messages[error.code]), error.code

    install_accounts(app, db)

    @app.get("/")
    def home():
        return render_template("home.html")

    def list_groups(owner_id=None):
        return db().execute("""
            SELECT g.*, a.name AS owner_name, count(s.id) AS students_count
            FROM groups g JOIN accounts a ON a.id = g.owner_id
            LEFT JOIN students s ON s.group_id = g.id
            WHERE (? IS NULL OR g.owner_id = ?) GROUP BY g.id ORDER BY g.archived, g.id DESC
        """, (owner_id, owner_id)).fetchall()

    def list_exams(owner_id=None, group_id=None):
        return db().execute("""
            SELECT e.*, g.name AS group_name, g.owner_id, a.name AS owner_name, count(p.code) AS total,
                   count(p.score) AS graded, count(p.answers) - count(p.score) AS reviews
            FROM exams e JOIN groups g ON g.id = e.group_id
            JOIN accounts a ON a.id = g.owner_id
            LEFT JOIN papers p ON p.exam_id = e.id
            WHERE (? IS NULL OR g.owner_id = ?) AND (? IS NULL OR g.id = ?)
            GROUP BY e.id ORDER BY e.id DESC
        """, (owner_id, owner_id, group_id, group_id)).fetchall()

    def catalog_owner():
        return None if g.is_admin else g.account["id"]

    def require_owner(item):
        can_manage = item["owner_id"] == g.account["id"]
        if not can_manage and request.method == "POST":
            abort(403)
        return can_manage

    def admin_page(show_add=False, status=200):
        users = db().execute("""
            SELECT a.id, a.name, a.email, count(DISTINCT g.id) AS groups_count,
                   count(DISTINCT e.id) AS exams_count
            FROM accounts a LEFT JOIN groups g ON g.owner_id = a.id
            LEFT JOIN exams e ON e.group_id = g.id
            GROUP BY a.id ORDER BY a.id DESC
        """).fetchall()
        return render_template("admin.html", users=users, exams=list_exams(), show_add=show_add), status

    @app.get("/panel")
    def dashboard():
        if g.is_admin:
            return admin_page(show_add=bool(request.args.get("qoshish")))
        groups = [group for group in list_groups(g.account["id"]) if not group["archived"]]
        exams = list_exams(g.account["id"])
        active = next((exam for exam in exams if exam["reviews"]), None)
        if active is None:
            active = next((exam for exam in exams if not exam["published"]), None)
        return render_template("dashboard.html", groups=groups, exams=exams, active=active)

    @app.post("/boshqaruv/foydalanuvchi")
    def create_user():
        if not g.is_admin:
            abort(403)
        try:
            name = checked_title(request.form.get("name", ""), "Ism")
            email = checked_email(request.form.get("email", ""))
            password = request.form.get("password", "")
            validate_password(password)
            with db() as connection:
                account_id = connection.execute("""
                    INSERT INTO accounts(name, email, password_hash) VALUES(?, ?, ?)
                """, (name, email, generate_password_hash(password))).lastrowid
        except ValueError as error:
            flash(str(error), "error")
            return admin_page(show_add=True, status=400)
        except sqlite3.IntegrityError:
            flash("Bu email bilan hisob ochilgan.", "error")
            return admin_page(show_add=True, status=409)
        flash(f"{name} uchun kabinet ochildi.", "success")
        return redirect(url_for("user_workspace", account_id=account_id), 303)

    @app.get("/boshqaruv/foydalanuvchi/<int:account_id>")
    def user_workspace(account_id):
        if not g.is_admin:
            abort(403)
        user = db().execute("SELECT id, name, email FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if user is None:
            abort(404)
        return render_template("user_workspace.html", user=user, groups=list_groups(account_id),
                               exams=list_exams(account_id))

    @app.get("/testlar")
    def exam_catalog():
        return render_template("catalog.html", exams=list_exams(catalog_owner()))

    @app.get("/guruhlar")
    def group_catalog():
        return render_template("catalog.html", groups=list_groups(catalog_owner()))

    @app.get("/skanerlash")
    def scan_catalog():
        exams = list_exams(g.account["id"])
        return render_template("catalog.html", exams=[exam for exam in exams if not exam["published"]], scan_mode=True)

    @app.post("/namuna")
    def start_demo():
        with db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            exam_id = connection.execute("SELECT demo_exam_id FROM accounts WHERE id = ?", (g.account["id"],)).fetchone()[0]
            if exam_id is None:
                owner = g.account["id"]
                group_name = "Namuna guruhi · sinov"
                while connection.execute("SELECT 1 FROM groups WHERE name = ? AND owner_id = ?", (group_name, owner)).fetchone():
                    group_name = f"Namuna guruhi · {token_urlsafe(4)}"
                group_id = connection.execute("INSERT INTO groups(name, owner_id) VALUES (?, ?)", (group_name, owner)).lastrowid
                connection.executemany("INSERT INTO students(group_id, name) VALUES (?, ?)", [
                    (group_id, "Namuna o‘quvchi 1"), (group_id, "Namuna o‘quvchi 2"),
                ])
                key = "ABCDABCDAB"
                exam_id = insert_exam(connection, group_id, "Matematika · namuna", 10, {"A": key}, {"A": demo_questions(key)}, owner)
                connection.execute("UPDATE accounts SET demo_exam_id = ? WHERE id = ?", (exam_id, g.account["id"]))
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="skanerlash"), 303)

    @app.route("/guruh/yangi", methods=["GET", "POST"])
    def new_group():
        if request.method == "POST":
            try:
                name = checked_title(request.form.get("name", ""), "Guruh nomi")
                students = roster_from_request()
                with db() as connection:
                    group_id = connection.execute("INSERT INTO groups(name, owner_id) VALUES (?, ?)", (name, g.account["id"])).lastrowid
                    connection.executemany(
                        "INSERT INTO students(group_id, name) VALUES (?, ?)",
                        [(group_id, student) for student in students],
                    )
                flash("Guruh yaratildi.", "success")
                target = "new_exam" if request.form.get("continue") else "group_detail"
                return redirect(url_for(target, **({"group": group_id} if target == "new_exam" else {"group_id": group_id})), 303)
            except ValueError as error:
                flash(str(error), "error")
            except sqlite3.IntegrityError:
                flash("Bu nomdagi guruh mavjud.", "error")
        return render_template("group.html", group=None, can_manage=True)

    @app.route("/guruh/<int:group_id>", methods=["GET", "POST"])
    def group_detail(group_id):
        group = db().execute("""
            SELECT g.*, a.name AS owner_name FROM groups g JOIN accounts a ON a.id = g.owner_id
            WHERE g.id = ? AND (g.owner_id = ? OR ?)
        """, (group_id, g.account["id"], g.is_admin)).fetchone()
        if group is None:
            abort(404)
        can_manage = require_owner(group)
        if request.method == "POST":
            try:
                action = request.form.get("action", "add")
                message = update_group(db(), group, action)
                flash(message, "success")
                return redirect(url_for("group_detail", group_id=group_id), 303)
            except ValueError as error:
                flash(str(error), "error")
            except sqlite3.IntegrityError:
                flash("Bu nomdagi guruh mavjud.", "error")
        students = db().execute("SELECT id, name FROM students WHERE group_id = ? ORDER BY id", (group_id,)).fetchall()
        exams = list_exams(group["owner_id"], group_id)
        return render_template("group.html", group=group, students=students, exams=exams, can_manage=can_manage)

    @app.route("/test/yangi", methods=["GET", "POST"])
    def new_exam():
        groups = db().execute("""
            SELECT g.*, count(s.id) AS student_count FROM groups g
            JOIN students s ON s.group_id = g.id WHERE g.owner_id = ? AND g.archived = 0
            GROUP BY g.id ORDER BY g.name
        """, (g.account["id"],)).fetchall()
        copy_id = request.values.get("copy", type=int)
        original = get_exam(copy_id) if copy_id else None
        if original and original["owner_id"] != g.account["id"]:
            abort(403)
        if original and original["owner_id"] != g.account["id"]:
            abort(403)
        preset_count = original["question_count"] if original else 30
        copy_variants = db().execute("SELECT label, answer_key FROM variants WHERE exam_id = ? ORDER BY rowid", (copy_id,)).fetchall() if original else []
        keys = [("A", "")]
        if request.method == "POST":
            labels = request.form.getlist("variant_label")
            raw_keys = request.form.getlist("variant_key")
            keys = list(zip_longest(labels, raw_keys, fillvalue=""))
            if not keys and request.form.get("keys"):
                for line in request.form["keys"].splitlines():
                    if line.strip():
                        label, _, key = line.partition(":")
                        keys.append((label, key))
            try:
                group_id = request.form.get("group_id", type=int)
                title = checked_title(request.form.get("title", ""), "Test nomi")
                count = request.form.get("custom_count", type=int) if request.form.get("question_count") == "custom" else request.form.get("question_count", type=int)
                if not questions_supported(count):
                    raise ValueError("5–60 savollik oddiy test yoki 90 savollik DTM formatini tanlang.")
                variants = parse_variants(keys, count)
                files = request.files.getlist("variant_pdf")
                if files and len(files) != len(variants):
                    raise ValueError("Savollar PDF’ini tegishli variantga biriktiring.")
                pdfs = {label: read_question_pdf(file) for label, file in zip(variants, files) if file.filename}
                if original and count == original["question_count"] and request.form.get("copy_pdf"):
                    for row in db().execute("SELECT variant, pdf FROM question_files WHERE exam_id = ?", (copy_id,)):
                        if row["variant"] in variants:
                            pdfs.setdefault(row["variant"], row["pdf"])
                exam_id = create_exam(db(), group_id, title, count, variants, pdfs, g.account["id"])
                flash("Test tayyor. QR-blankalarni yuklab oling.", "success")
                return redirect(url_for("exam_detail", exam_id=exam_id), 303)
            except ValueError as error:
                flash(str(error), "error")
        elif original:
            keys = [(variant["label"], variant["answer_key"]) for variant in copy_variants]
        params = request.form if request.method == "POST" else request.args
        selected_group = params.get("group_id" if request.method == "POST" else "group", type=int)
        if selected_group is None:
            allowed = {group["id"] for group in groups}
            if original and original["group_id"] in allowed:
                selected_group = original["group_id"]
            elif len(groups) == 1:
                selected_group = groups[0]["id"]
        return render_template("new_exam.html", groups=groups,
                               selected_group=selected_group, keys=keys or [("A", "")],
                               original=original, preset_count=preset_count)

    def get_exam(exam_id):
        exam = db().execute("""
            SELECT e.*, g.name AS group_name, g.owner_id, a.name AS owner_name FROM exams e
            JOIN groups g ON g.id = e.group_id JOIN accounts a ON a.id = g.owner_id
            WHERE e.id = ? AND (g.owner_id = ? OR ?)
        """, (exam_id, g.account["id"], g.is_admin)).fetchone()
        if exam is None:
            abort(404)
        require_owner(exam)
        return exam

    def exam_papers(exam_id):
        return db().execute(PAPERS + "WHERE p.exam_id = ? ORDER BY p.student_id", (exam_id,)).fetchall()

    def exam_page(exam, outcomes=(), retry=None):
        papers = exam_papers(exam["id"])
        variants = db().execute("""
            SELECT v.label, f.variant IS NOT NULL AS has_pdf
            FROM variants v LEFT JOIN question_files f ON f.exam_id = v.exam_id AND f.variant = v.label
            WHERE v.exam_id = ? ORDER BY v.rowid
        """, (exam["id"],)).fetchall()
        papers = sorted(papers, key=lambda paper: (paper["answers"] is None, paper["score"] is not None))
        grades = [paper["score"] for paper in papers if paper["score"] is not None]
        review_count = sum(p["answers"] is not None and p["score"] is None for p in papers)
        scan_counts = {status: sum(row["status"] == status for row in outcomes)
                       for status in ("graded", "review", "duplicate")}
        return render_template(
            "exam.html", exam=exam, papers=papers, variants=variants, outcomes=outcomes,
            graded_count=len(grades), review_count=review_count, scan_counts=scan_counts, retry=retry,
            can_manage=exam["owner_id"] == g.account["id"],
            max_score=sum(weights(exam["question_count"])),
            average=sum(grades) / len(grades) if grades else None,
            is_demo=exam["id"] == g.account["demo_exam_id"],
        )

    @app.get("/test/<int:exam_id>")
    def exam_detail(exam_id):
        exam = get_exam(exam_id)
        retry = None
        if request.args.get("qayta") and not exam["published"] and exam["owner_id"] == g.account["id"]:
            paper = get_paper(exam_id, request.args["qayta"])
            if paper["answers"] is not None and paper["score"] is None:
                retry = paper
        return exam_page(exam, retry=retry)

    @app.get("/test/<int:exam_id>/blankalar.pdf")
    def blanks(exam_id):
        exam = get_exam(exam_id)
        paper_code = request.args.get("varaq")
        papers = [get_paper(exam_id, paper_code)] if paper_code else exam_papers(exam_id)
        data = make_blanks(exam, papers)
        if paper_code and request.args.get("paket"):
            source = db().execute("SELECT pdf FROM question_files WHERE exam_id = ? AND variant = ?", (exam_id, papers[0]["variant"])).fetchone()
            if source:
                with pymupdf.open(stream=source[0], filetype="pdf") as questions, pymupdf.open(stream=data, filetype="pdf") as form:
                    questions.insert_pdf(form, links=False, annots=False)
                    data = questions.tobytes(deflate=True, garbage=3)
        name = "varaq" if paper_code else "blankalar"
        return Response(data, mimetype="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="test-{exam_id}-{name}.pdf"',
        })

    def demo_sample(exam_id):
        exam = get_exam(exam_id)
        owner_demo = db().execute("SELECT demo_exam_id FROM accounts WHERE id = ?", (exam["owner_id"],)).fetchone()[0]
        if exam_id != owner_demo:
            abort(404)
        paper = exam_papers(exam_id)[0]
        key = paper["answer_key"]
        marked = [*key[:-2], OPTIONS[(OPTIONS.index(key[-2]) + 1) % len(OPTIONS)], ""]
        filled = make_blanks(exam, [paper], marked)
        with pymupdf.open(stream=filled, filetype="pdf") as document:
            image = document[0].get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), colorspace=pymupdf.csGRAY)
            return exam, image.tobytes("png")

    @app.get("/test/<int:exam_id>/namuna.png")
    def download_sample(exam_id):
        _, image = demo_sample(exam_id)
        return Response(image, mimetype="image/png", headers={
            "Content-Disposition": 'attachment; filename="boyalgan-namuna.png"',
        })

    @app.post("/test/<int:exam_id>/namuna")
    def grade_sample(exam_id):
        exam, data = demo_sample(exam_id)
        outcome = process_scan(exam, next(iter_images(data)))
        if outcome["status"] == "graded":
            flash(f"Namuna baholandi · {format_points(outcome['score'])} / 10 ball.", "success")
        else:
            flash(outcome.get("message") or "Namuna natijasini pastdagi jadvaldan ko‘ring.",
                  "error" if outcome["status"] == "error" else "success")
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="natijalar"), 303)

    @app.post("/test/<int:exam_id>/savollar")
    def attach_questions(exam_id):
        get_exam(exam_id)
        label = request.form.get("variant", "")
        variant = db().execute("SELECT 1 FROM variants WHERE exam_id = ? AND label = ?", (exam_id, label)).fetchone()
        upload = request.files.get("questions")
        try:
            if not variant or not upload or not upload.filename:
                raise ValueError("Variant va savollar PDF’ini tanlang.")
            data = read_question_pdf(upload)
            with db() as connection:
                connection.execute("""
                    INSERT INTO question_files(exam_id, variant, pdf) VALUES (?, ?, ?)
                    ON CONFLICT(exam_id, variant) DO UPDATE SET pdf = excluded.pdf
                """, (exam_id, label, data))
            flash(f"{label} varianti uchun savollar PDF’i saqlandi.", "success")
        except ValueError as error:
            flash(str(error), "error")
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="savollar"), 303)

    @app.get("/test/<int:exam_id>/savollar/<label>.pdf")
    def download_questions(exam_id, label):
        get_exam(exam_id)
        row = db().execute("SELECT pdf FROM question_files WHERE exam_id = ? AND variant = ?", (exam_id, label)).fetchone()
        if row is None:
            abort(404)
        return Response(row[0], mimetype="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="test-{exam_id}-{label}-savollar.pdf"',
        })

    @app.route("/test/<int:exam_id>/kalit/<label>", methods=["GET", "POST"])
    def edit_key(exam_id, label):
        exam = get_exam(exam_id)
        variant = db().execute("SELECT * FROM variants WHERE exam_id = ? AND label = ?", (exam_id, label)).fetchone()
        if variant is None:
            abort(404)
        if exam["published"] or exam["owner_id"] != g.account["id"]:
            if request.method == "POST":
                flash("Kalitni tahrirlash uchun testni qayta oching.", "error")
                return redirect(url_for("exam_detail", exam_id=exam_id), 303)
            return render_template("edit_key.html", exam=exam, label=label, key=variant["answer_key"], read_only=True)
        raw = request.form.get("variant_key", variant["answer_key"])
        if request.method == "POST":
            try:
                key = parse_key(raw, exam["question_count"])
                with db() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if get_exam(exam_id)["published"]:
                        raise ValueError("Test hozirgina e’lon qilindi. Avval uni qayta oching.")
                    current = connection.execute(
                        "SELECT answer_key FROM variants WHERE exam_id = ? AND label = ?", (exam_id, label)
                    ).fetchone()[0]
                    if answer_version(current) != request.form.get("version"):
                        flash("Kalit boshqa oynada yangilandi. Yangi qiymatni tekshirib ko‘ring.", "error")
                        return redirect(url_for("edit_key", exam_id=exam_id, label=label), 303)
                    connection.execute("UPDATE variants SET answer_key = ? WHERE exam_id = ? AND label = ?", (key, exam_id, label))
                    papers = connection.execute(
                        "SELECT code, answers FROM papers WHERE exam_id = ? AND variant = ? AND score IS NOT NULL",
                        (exam_id, label),
                    ).fetchall()
                    connection.executemany("UPDATE papers SET score = ? WHERE code = ?", [
                        (score(json.loads(paper["answers"]), key), paper["code"]) for paper in papers
                    ])
                flash(f"{label} varianti kaliti saqlandi. Mavjud ballar qayta hisoblandi.", "success")
                return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="materiallar"), 303)
            except ValueError as error:
                flash(str(error), "error")
        return render_template("edit_key.html", exam=exam, label=label, key=raw, version=answer_version(variant["answer_key"]))

    def process_scan(exam, image, retry=None):
        try:
            aligned = align_page(image)
            code = read_sheet_id(aligned)
            if retry is not None and code != retry["code"]:
                return {"status": "error", "message": "Qayta skan uchun tanlangan o‘quvchining blankasini yuklang."}
            if not db().execute("SELECT 1 FROM papers WHERE exam_id = ? AND code = ?", (exam["id"], code)).fetchone():
                return {"status": "wrong_exam"}
            result = read_answers(aligned, code, exam["question_count"])
            row, status, points = save_scan(db(), exam["id"], result, retry=retry)
            return {"status": status, "student": row["student_name"] if row else None,
                    "score": points, "code": code}
        except ScanError as error:
            return {"status": "error", "message": str(error)}
        except cv2.error:
            return {"status": "error", "message": "Surat o‘qilmadi. Qayta suratga oling."}

    @app.post("/test/<int:exam_id>/skan")
    def scan(exam_id):
        exam = get_exam(exam_id)
        if exam["published"]:
            abort(400, "Skanerlash uchun testni qayta oching.")
        uploads = [file for name in ("photo", "scan") for file in request.files.getlist(name) if file.filename]
        if not uploads:
            abort(400, "JPG, PNG yoki PDF faylni tanlang.")
        if len(uploads) > MAX_PAGES:
            abort(400, f"Bir yuklamada ko‘pi bilan {MAX_PAGES} ta fayl tanlang.")
        retry = None
        if request.form.get("retry_code"):
            retry = get_paper(exam_id, request.form["retry_code"])
            if retry["score"] is not None or retry["answers"] is None:
                abort(400, "Varaq holati o‘zgargan. Natijalarni yangilang.")
            if len(uploads) != 1:
                abort(400, "Qayta skanerlash uchun bitta fayl tanlang.")
            upload = uploads[0]
            try:
                with closing(iter_images(upload.read())) as images:
                    image = next(images, None)
                    if image is None or next(images, None) is not None:
                        raise ScanError("Qayta skanerlash uchun bir sahifali fayl tanlang.")
                outcome = process_scan(exam, image, retry=retry)
            except ScanError as error:
                outcome = {"status": "error", "message": str(error)}
            waiting = retry if outcome["status"] == "error" else None
            return exam_page(get_exam(exam_id), [{"filename": upload.filename, **outcome}], retry=waiting)
        outcomes = []
        pages = 0
        for upload in uploads:
            try:
                for page, image in enumerate(iter_images(upload.read()), 1):
                    if pages >= MAX_PAGES:
                        outcomes.append({"status": "error", "message": f"{MAX_PAGES} ta sahifa ko‘rildi. Qolgan varaqlarni alohida yuklang."})
                        return exam_page(get_exam(exam_id), outcomes)
                    pages += 1
                    outcomes.append({"page": page, "filename": upload.filename, **process_scan(exam, image)})
            except ScanError as error:
                outcomes.append({"filename": upload.filename, "status": "error", "message": str(error)})
        return exam_page(get_exam(exam_id), outcomes)

    def get_paper(exam_id, code):
        paper = db().execute(PAPERS + "WHERE p.exam_id = ? AND p.code = ?", (exam_id, code)).fetchone()
        if paper is None:
            abort(404)
        return paper

    @app.post("/test/<int:exam_id>/varaq/<code>/variant")
    def assign_variant(exam_id, code):
        get_exam(exam_id)
        get_paper(exam_id, code)
        label = request.form.get("variant", "")
        with db() as connection:
            updated = connection.execute("""
                UPDATE papers SET code = CASE WHEN variant = ? THEN code ELSE ? END, variant = ?
                WHERE code = ? AND exam_id = ? AND answers IS NULL
                AND EXISTS(SELECT 1 FROM variants WHERE exam_id = ? AND label = ?)
                AND EXISTS(SELECT 1 FROM exams WHERE id = ? AND published = 0)
            """, (label, token_hex(12), label, code, exam_id, exam_id, label, exam_id))
        flash("Variant saqlandi. Avval chop etilgan bo‘lsa, yangi varaqni yuklab oling." if updated.rowcount
              else "Variantni faqat tekshirilmagan, ochiq varaqda almashtirish mumkin.",
              "success" if updated.rowcount else "error")
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="taqsimot"), 303)

    @app.post("/test/<int:exam_id>/varaq/<code>/qayta")
    def retry_paper(exam_id, code):
        exam = get_exam(exam_id)
        paper = get_paper(exam_id, code)
        if not exam["published"] and paper["answers"] is not None and paper["score"] is None:
            return redirect(url_for("exam_detail", exam_id=exam_id, qayta=code, _anchor="skanerlash"), 303)
        flash("Varaq holati o‘zgargan. Natijalarni tekshiring.", "error")
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="natijalar"), 303)

    @app.route("/test/<int:exam_id>/tekshiruv/<code>", methods=["GET", "POST"])
    def review(exam_id, code):
        exam = get_exam(exam_id)
        paper = get_paper(exam_id, code)
        if exam["published"]:
            return redirect(url_for("exam_detail", exam_id=exam_id))
        can_manage = exam["owner_id"] == g.account["id"]
        if not can_manage and paper["answers"] is None:
            abort(404)
        count = exam["question_count"]
        source = paper["answers"]
        version = answer_version(source)
        answers = json.loads(source) if source is not None else [""] * count
        if request.method == "POST":
            submitted = [request.form.get(f"q{index + 1}", value) for index, value in enumerate(answers)]
            if request.form.get("version") != version:
                flash("Javoblar boshqa oynada yangilandi. Yangi qiymatlarni tekshirib ko‘ring.", "error")
                return redirect(url_for("review", exam_id=exam_id, code=code), 303)
            allowed = (*OPTIONS, "")
            answers = ["" if value == "blank" else value for value in submitted]
            if any(value not in allowed for value in answers):
                answers = [value if value in allowed else "?" for value in answers]
                flash("Har bir savolga javob yoki «Bo‘sh»ni tanlang.", "error")
            else:
                with db() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    current_key = get_paper(exam_id, code)["answer_key"]
                    updated = connection.execute("""
                        UPDATE papers SET answers = ?, score = ?, review_image = NULL
                        WHERE code = ? AND answers IS ?
                          AND EXISTS(SELECT 1 FROM exams WHERE id = ? AND published = 0)
                    """, (json.dumps(answers), score(answers, current_key), code, source, exam_id))
                if updated.rowcount:
                    flash("Ball saqlandi.", "success")
                    return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="natijalar"), 303)
                flash("Javoblar boshqa oynada yangilandi. Yangi qiymatlarni tekshirib ko‘ring.", "error")
                return redirect(url_for("review", exam_id=exam_id, code=code), 303)
        has_image = db().execute("SELECT review_image IS NOT NULL FROM papers WHERE code = ?", (code,)).fetchone()[0]
        uncertain = [index for index, value in enumerate(answers) if value == "?"]
        return render_template("review.html", exam=exam, paper=paper, answers=answers,
                               uncertain=uncertain, has_image=has_image, version=version, can_manage=can_manage)

    @app.get("/test/<int:exam_id>/tekshiruv/<code>/surat")
    def review_image(exam_id, code):
        get_exam(exam_id)
        row = db().execute("SELECT review_image FROM papers WHERE code = ? AND exam_id = ?", (code, exam_id)).fetchone()
        if row is None or row[0] is None:
            abort(404)
        return Response(row[0], mimetype="image/jpeg")

    @app.post("/test/<int:exam_id>/elon")
    def publish(exam_id):
        get_exam(exam_id)
        with db() as connection:
            if request.form.get("action") == "reopen":
                connection.execute("UPDATE exams SET published = 0 WHERE id = ?", (exam_id,))
                flash("Test qayta ochildi. Shaxsiy havolalar vaqtincha yopildi.", "success")
            else:
                updated = connection.execute("""
                    UPDATE exams SET published = 1 WHERE id = ?
                    AND EXISTS(SELECT 1 FROM papers WHERE exam_id = ? AND score IS NOT NULL)
                    AND NOT EXISTS(SELECT 1 FROM papers WHERE exam_id = ? AND answers IS NOT NULL AND score IS NULL)
                """, (exam_id, exam_id, exam_id))
                if updated.rowcount:
                    flash("Natijalar e’lon qilindi. Shaxsiy havolalar ishlayapti.", "success")
                else:
                    flash("Avval blankalarni tekshiring va shubhali javoblarni tasdiqlang.", "error")
        return redirect(url_for("exam_detail", exam_id=exam_id, _anchor="natijalar"), 303)

    def result_page(exam, paper, private=False):
        answers = json.loads(paper["answers"])
        wrong = [(index, answer, key) for index, (answer, key) in enumerate(zip(answers, paper["answer_key"]), 1)
                 if answer != key]
        max_score = sum(weights(exam["question_count"]))
        return render_template(
            "result.html", exam=exam, paper=paper, wrong=wrong, private=private, max_score=max_score,
            correct=len(answers) - len(wrong), blank=answers.count(""),
        )

    @app.get("/test/<int:exam_id>/natija/<code>")
    def paper_result(exam_id, code):
        exam = get_exam(exam_id)
        paper = get_paper(exam_id, code)
        if paper["score"] is None:
            abort(404)
        return result_page(exam, paper, private=True)

    @app.get("/natija/<token>")
    def student_result(token):
        paper = db().execute(PAPERS + """
            JOIN exams e ON e.id = p.exam_id
            WHERE p.result_token = ? AND p.score IS NOT NULL AND e.published = 1
        """, (token,)).fetchone()
        if paper is None:
            abort(404)
        exam = db().execute("SELECT title, question_count FROM exams WHERE id = ?", (paper["exam_id"],)).fetchone()
        return result_page(exam, paper)

    @app.get("/test/<int:exam_id>/tahlil")
    def exam_report(exam_id):
        exam = get_exam(exam_id)
        papers = exam_papers(exam_id)
        graded = [paper for paper in papers if paper["score"] is not None]
        by_variant = {}
        for paper in graded:
            by_variant.setdefault(paper["variant"], []).append(paper)
        breakdown = []
        for label, rows in by_variant.items():
            answers = [json.loads(row["answers"]) for row in rows]
            misses = sorted([
                (index + 1, sum(row[index] != correct for row in answers), sum(not row[index] for row in answers))
                for index, correct in enumerate(rows[0]["answer_key"])
            ], key=lambda row: (-row[1], row[0]))
            breakdown.append((label, len(rows), [item for item in misses if item[1]][:8]))
        values = [paper["score"] for paper in graded]
        return render_template("report.html", exam=exam, graded=len(graded), total=len(papers),
                               max_score=sum(weights(exam["question_count"])),
                               best=max(values) if values else None,
                               average=sum(values) / len(values) if values else None, breakdown=breakdown)

    @app.get("/test/<int:exam_id>/natijalar.csv")
    def export_csv(exam_id):
        exam = get_exam(exam_id)
        output = io.StringIO()
        output.write("\ufeff")
        writer = csv.writer(output)
        writer.writerow(["O‘quvchi", "Variant", "Holat", "Ball", "Maksimal ball", "Shaxsiy havola"])
        for paper in exam_papers(exam_id):
            graded = paper["score"] is not None
            link = url_for("student_result", token=paper["result_token"], _external=True) if graded and exam["published"] else ""
            status = "Baholandi" if graded else ("Tekshirish kerak" if paper["answers"] is not None else "Kutilmoqda")
            name = paper["student_name"]
            if name.lstrip().startswith(("=", "+", "-", "@")):
                name = "'" + name
            writer.writerow([name, paper["variant"], status, format_points(paper["score"]) if graded else "",
                             format_points(sum(weights(exam["question_count"]))), link])
        return Response(output.getvalue(), mimetype="text/csv", headers={
            "Content-Disposition": f'attachment; filename="test-{exam_id}-natijalar.csv"',
        })

    return app


def format_points(tenths):
    return f"{tenths / 10:.1f}".removesuffix(".0")


def read_question_pdf(upload):
    data = upload.read(QUESTION_PDF_LIMIT + 1)
    check_question_pdf(data)
    return data


def answer_version(value):
    return sha256((value or "").encode()).hexdigest()


def roster_from_request():
    upload = request.files.get("roster")
    if not upload or not upload.filename:
        return parse_roster(request.form.get("students", ""))
    data = upload.read(128 * 1024 + 1)
    if len(data) > 128 * 1024:
        raise ValueError("Ro‘yxat fayli 128 KB dan kichik bo‘lsin.")
    try:
        text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    except UnicodeError as error:
        raise ValueError("Excel’dan CSV UTF-8 qilib saqlang yoki ro‘yxatni ko‘chirib kiriting.") from error
    return parse_roster(text)


def update_group(connection, group, action):
    group_id = group["id"]
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        if action == "archive":
            archived = request.form.get("archived") == "1"
            connection.execute("UPDATE groups SET archived = ? WHERE id = ?", (archived, group_id))
            return "Guruh arxivlandi." if archived else "Guruh faol ro‘yxatga qaytarildi."
        if action == "rename":
            name = checked_title(request.form.get("name", ""), "Guruh nomi")
            connection.execute("UPDATE groups SET name = ? WHERE id = ?", (name, group_id))
            return "Guruh nomi saqlandi."
        if action == "student":
            name = checked_title(request.form.get("name", ""), "O‘quvchi ismi")
            updated = connection.execute("UPDATE students SET name = ? WHERE id = ? AND group_id = ?",
                                         (name, request.form.get("student", type=int), group_id))
            if not updated.rowcount:
                raise ValueError("O‘quvchi bu guruhda topilmadi.")
            return "O‘quvchi ismi saqlandi."
        if connection.execute("SELECT archived FROM groups WHERE id = ?", (group_id,)).fetchone()[0]:
            raise ValueError("O‘quvchi qo‘shish uchun guruhni arxivdan qaytaring.")
        additions = roster_from_request()
        total = connection.execute("SELECT count(*) FROM students WHERE group_id = ?", (group_id,)).fetchone()[0]
        if total + len(additions) > MAX_STUDENTS:
            raise ValueError(f"Guruhda ko‘pi bilan {MAX_STUDENTS} o‘quvchi bo‘lishi mumkin.")
        connection.executemany("INSERT INTO students(group_id, name) VALUES (?, ?)", [(group_id, student) for student in additions])
        return f"{len(additions)} o‘quvchi qo‘shildi."


def demo_questions(key):
    with pymupdf.open() as document:
        page = document.new_page(width=595, height=842)
        page.insert_text((54, 65), "Matematika / namuna testi", fontsize=20)
        for index, correct in enumerate(key, 1):
            target = index * 2 + 3
            answers = [target + position - OPTIONS.index(correct) for position in range(4)]
            y = 108 + 56 * (index - 1)
            page.insert_text((54, y), f"{index}.  {index * 2} + 3 = ?", fontsize=14)
            page.insert_text((67, y + 20), "     ".join(f"{letter}) {value}" for letter, value in zip(OPTIONS, answers)), fontsize=12)
        return document.tobytes(deflate=True)
