import hmac
import re
import sqlite3
from collections import deque
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from flask import flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .store import checked_title


def current_account(db, legacy_enabled):
    teacher = session.get("teacher")
    if type(teacher) is bool and teacher and legacy_enabled:
        return db().execute("SELECT * FROM accounts WHERE id = 0").fetchone()
    if type(teacher) is int and teacher > 0:
        return db().execute(
            "SELECT * FROM accounts WHERE id = ? AND session_version = ?",
            (teacher, session.get("version")),
        ).fetchone()
    return None


def sign_in(account):
    session.clear()
    session.permanent = True
    session["teacher"] = account["id"] if account["id"] else True
    session["version"] = account["session_version"]


def destination():
    value = request.values.get("next", "")
    if value.startswith("/") and not value.startswith("//") and "\\" not in value and not any(ord(c) < 32 for c in value):
        return value
    return url_for("dashboard")


def validate_password(password):
    if not 8 <= len(password) <= 128:
        raise ValueError("8–128 belgili parol kiriting.")


def install_accounts(app, db, legacy_password):
    legacy_hash = generate_password_hash(legacy_password) if legacy_password else None
    dummy_hash = generate_password_hash(token_urlsafe(24))
    attempts = deque(maxlen=400)
    attempts_lock = Lock()

    def allow_attempt(email):
        now = monotonic()
        ip = request.remote_addr
        with attempts_lock:
            while attempts and now - attempts[0][0] > 300:
                attempts.popleft()
            if sum(1 for _, source, _ in attempts if source == ip) >= 60 or sum(
                1 for _, source, key in attempts if source == ip and key == email
            ) >= 10:
                return False
            attempts.append((now, ip, email))
        return True

    def lookup(email):
        return db().execute("SELECT * FROM accounts WHERE email = ? AND id > 0", (email,)).fetchone()

    @app.route("/kirish", methods=["GET", "POST"])
    def login():
        if g.account is not None:
            return redirect(destination())
        if request.method == "POST":
            email = request.form.get("email", "").strip().casefold()[:254]
            supplied = request.form.get("password", "")
            if allow_attempt(email):
                account = lookup(email) if email else None
                candidate = account["password_hash"] if account else (legacy_hash if not email else None)
                valid = len(supplied) <= 512 and check_password_hash(candidate or dummy_hash, supplied)
                if valid and candidate:
                    sign_in(account or db().execute("SELECT * FROM accounts WHERE id = 0").fetchone())
                    return redirect(destination(), 303)
                flash("Email yoki parol xato.", "error")
            else:
                flash("Urinishlar ko‘payib ketdi. Besh daqiqadan keyin qayta urinib ko‘ring.", "error")
        return render_template("login.html", allow_legacy=bool(legacy_hash), next_page=destination())

    @app.route("/royxatdan-otish", methods=["GET", "POST"])
    def register():
        if g.account is not None:
            return redirect(url_for("dashboard"))
        import_code = db().execute("SELECT value FROM app_settings WHERE key = 'legacy_import'").fetchone()
        if request.method == "POST":
            try:
                name = checked_title(request.form.get("name", ""), "Ism")
                email = request.form.get("email", "").strip().casefold()
                if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
                    raise ValueError("Email manzilini to‘g‘ri kiriting.")
                if not allow_attempt(email):
                    raise ValueError("Besh daqiqadan keyin qayta urinib ko‘ring.")
                password = request.form.get("password", "")
                validate_password(password)
                supplied = request.form.get("import_code", "").strip()
                recovery = token_urlsafe(15)
                password_hash = generate_password_hash(password)
                recovery_hash = generate_password_hash(recovery)
                with db() as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    if supplied:
                        current = connection.execute("SELECT value FROM app_settings WHERE key = 'legacy_import'").fetchone()
                        if current is None or not hmac.compare_digest(current[0].encode(), supplied.encode()):
                            raise ValueError("Ko‘chirish kodi xato yoki ishlatilgan.")
                    account_id = connection.execute("""
                        INSERT INTO accounts(name, email, password_hash, recovery_hash) VALUES(?, ?, ?, ?)
                    """, (name, email, password_hash, recovery_hash)).lastrowid
                    if supplied:
                        connection.execute("UPDATE groups SET owner_id = ? WHERE owner_id = 0", (account_id,))
                        connection.execute("DELETE FROM app_settings WHERE key = 'legacy_import'")
                sign_in(lookup(email))
                session["new_recovery"] = recovery
                return redirect(url_for("profile"), 303)
            except ValueError as error:
                flash(str(error), "error")
            except sqlite3.IntegrityError:
                flash("Bu email orqali hisob ochilgan. Kirish sahifasidan foydalaning.", "error")
        return render_template("register.html", can_import=import_code is not None)

    @app.route("/parolni-tiklash", methods=["GET", "POST"])
    def recover():
        if request.method == "POST":
            email = request.form.get("email", "").strip().casefold()[:254]
            account = lookup(email)
            code = request.form.get("recovery", "").strip()
            if allow_attempt(email) and len(code) <= 80 and check_password_hash(
                (account["recovery_hash"] if account else None) or dummy_hash, code
            ) and account:
                try:
                    password = request.form.get("password", "")
                    validate_password(password)
                    recovery = token_urlsafe(15)
                    with db() as connection:
                        changed = connection.execute("""
                            UPDATE accounts SET password_hash = ?, recovery_hash = ?, session_version = session_version + 1
                            WHERE id = ? AND recovery_hash = ?
                        """, (generate_password_hash(password), generate_password_hash(recovery), account["id"], account["recovery_hash"]))
                    if changed.rowcount:
                        sign_in(lookup(email))
                        session["new_recovery"] = recovery
                        flash("Yangi parol saqlandi.", "success")
                        return redirect(url_for("profile"), 303)
                except ValueError as error:
                    flash(str(error), "error")
                    return render_template("recover.html")
            flash("Email yoki tiklash kodi mos kelmadi. Qayta tekshiring.", "error")
        return render_template("recover.html")

    @app.route("/sozlamalar", methods=["GET", "POST"])
    def profile():
        account = g.account
        if not account["id"]:
            return render_template("profile.html", account=account, recovery=None)
        if request.method == "POST":
            try:
                name = checked_title(request.form.get("name", account["name"]), "Ism")
                action = request.form.get("action")
                if action == "name":
                    with db() as connection:
                        connection.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, account["id"]))
                    flash("Profil yangilandi.", "success")
                elif action == "password":
                    current = request.form.get("current", "")
                    if len(current) > 128 or not check_password_hash(account["password_hash"], current):
                        raise ValueError("Joriy parol xato.")
                    password = request.form.get("password", "")
                    validate_password(password)
                    recovery = token_urlsafe(15)
                    with db() as connection:
                        changed = connection.execute("""
                            UPDATE accounts SET password_hash = ?, recovery_hash = ?, session_version = session_version + 1
                            WHERE id = ? AND session_version = ?
                        """, (generate_password_hash(password), generate_password_hash(recovery), account["id"], account["session_version"]))
                    if not changed.rowcount:
                        raise ValueError("Sozlamalar boshqa oynada yangilandi. Qayta kiring.")
                    sign_in(lookup(account["email"]))
                    session["new_recovery"] = recovery
                    flash("Parol yangilandi.", "success")
            except ValueError as error:
                flash(str(error), "error")
            return redirect(url_for("profile"), 303)
        return render_template("profile.html", account=account, recovery=session.pop("new_recovery", None))

    @app.post("/chiqish")
    def logout():
        session.clear()
        return redirect(url_for("login"), 303)
