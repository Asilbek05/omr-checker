import re
import sqlite3
from collections import deque
from hashlib import sha256
from secrets import token_urlsafe
from threading import Lock
from time import monotonic, time

from flask import abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .reset_mail import PasswordResetMailer, SMTPSettings
from .store import clean_text


RESET_LIFETIME = 30 * 60
RESET_RESEND_DELAY = 60
RESET_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")
RESET_NOTICE = "Agar email hisobga bog‘langan bo‘lsa, tiklash havolasi yuboriladi."


ADMIN_ID = 0


def current_account(db):
    teacher = session.get("teacher")
    if type(teacher) is int:
        return db().execute(
            "SELECT * FROM accounts WHERE id = ? AND session_version = ? AND password_hash != ''",
            (teacher, session.get("version")),
        ).fetchone()
    return None


def sign_in(account):
    session.clear()
    session.permanent = True
    session["teacher"] = account["id"]
    session["version"] = account["session_version"]


def destination():
    value = request.values.get("next", "")
    if value.startswith("/") and not value.startswith("//") and "\\" not in value and not any(ord(c) < 32 for c in value):
        return value
    return url_for("home")


def validate_password(password):
    if not 8 <= len(password) <= 128:
        raise ValueError("8–128 belgili parol kiriting.")


def checked_email(raw):
    email = raw.strip().casefold()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("Email manzilini to‘g‘ri kiriting.")
    return email


def initialize_admin(connection, password, email):
    admin = connection.execute("SELECT email, password_hash FROM accounts WHERE id = ?", (ADMIN_ID,)).fetchone()
    try:
        with connection:
            if not admin["password_hash"]:
                if not password:
                    return False
                validate_password(password)
                connection.execute("""
                    UPDATE accounts SET name = 'Admin', email = ?, password_hash = ?
                    WHERE id = ? AND password_hash = ''
                """, (checked_email(email) if email else "", generate_password_hash(password), ADMIN_ID))
            elif not admin["email"] and email:
                connection.execute("UPDATE accounts SET email = ? WHERE id = ? AND email = ''",
                                   (checked_email(email), ADMIN_ID))
    except sqlite3.IntegrityError as error:
        raise ValueError("Admin uchun boshqa hisoblarda ishlatilmagan email kiriting.") from error
    return True


def install_accounts(app, db):
    smtp_settings = SMTPSettings.from_environment()
    mailer = PasswordResetMailer(smtp_settings, app.logger) if smtp_settings else None
    app.config["PASSWORD_RESET_ENABLED"] = mailer is not None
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
        return db().execute("SELECT * FROM accounts WHERE email = ? AND password_hash != ''", (email,)).fetchone()

    @app.route("/kirish", methods=["GET", "POST"])
    def login():
        if g.account is not None:
            return redirect(destination())
        if request.method == "POST":
            email = request.form.get("email", "").strip().casefold()[:254]
            supplied = request.form.get("password", "")
            if allow_attempt(email):
                account = lookup(email)
                candidate = account["password_hash"] if account else dummy_hash
                valid = len(supplied) <= 128 and check_password_hash(candidate, supplied)
                if valid and account:
                    sign_in(account)
                    return redirect(destination(), 303)
                flash("Email yoki parol xato.", "error")
            else:
                flash("Urinishlar ko‘payib ketdi. Besh daqiqadan keyin qayta urinib ko‘ring.", "error")
        admin = db().execute("SELECT email, password_hash FROM accounts WHERE id = ?", (ADMIN_ID,)).fetchone()
        return render_template("login.html", allow_empty_email=bool(admin["password_hash"] and not admin["email"]),
                               next_page=destination())

    @app.route("/parolni-tiklash", methods=["GET", "POST"])
    def recover():
        if request.method == "POST" and mailer:
            email = request.form.get("email", "").strip().casefold()[:254]
            if allow_attempt(f"reset:{email}"):
                account = lookup(email) if email else None
                if account:
                    token = token_urlsafe(32)
                    digest = sha256(token.encode()).hexdigest()
                    expires = int(time()) + RESET_LIFETIME
                    with db() as connection:
                        issued = connection.execute("""
                            INSERT INTO password_resets(account_id, token_hash, expires_at)
                            SELECT id, ?, ? FROM accounts WHERE id = ? AND session_version = ?
                            ON CONFLICT(account_id) DO UPDATE SET
                                token_hash = excluded.token_hash,
                                expires_at = excluded.expires_at
                            WHERE password_resets.expires_at <= excluded.expires_at - ?
                        """, (digest, expires, account["id"], account["session_version"], RESET_RESEND_DELAY))
                    if issued.rowcount and not mailer.enqueue(email, url_for("reset_password", token=token)):
                        with db() as connection:
                            connection.execute("DELETE FROM password_resets WHERE token_hash = ?", (digest,))
            flash(RESET_NOTICE, "success")
            return redirect(url_for("recover"), 303)
        return render_template("recover.html")

    @app.route("/parolni-yangilash/<token>", methods=["GET", "POST"])
    def reset_password(token):
        if not RESET_TOKEN_PATTERN.fullmatch(token):
            return render_template("reset_password.html", valid=False), 400
        digest = sha256(token.encode()).hexdigest()
        reset = db().execute("""
            SELECT account_id FROM password_resets WHERE token_hash = ? AND expires_at > ?
        """, (digest, int(time()))).fetchone()
        if reset is None:
            return render_template("reset_password.html", valid=False), 400

        if request.method == "POST":
            new_password = request.form.get("password", "")
            try:
                validate_password(new_password)
                if new_password != request.form.get("confirm_password"):
                    raise ValueError("Parollar mos kelmadi.")
                password_hash = generate_password_hash(new_password)
                with db() as connection:
                    consumed = connection.execute("""
                        DELETE FROM password_resets WHERE token_hash = ? AND expires_at > ?
                    """, (digest, int(time())))
                    if not consumed.rowcount:
                        return render_template("reset_password.html", valid=False), 400
                    connection.execute("""
                        UPDATE accounts SET password_hash = ?, session_version = session_version + 1
                        WHERE id = ?
                    """, (password_hash, reset["account_id"]))
                session.clear()
                flash("Yangi parol saqlandi. Hisobingizga kiring.", "success")
                return redirect(url_for("login"), 303)
            except ValueError as error:
                flash(str(error), "error")
        return render_template("reset_password.html", valid=True)

    def teachers():
        return db().execute("""
            SELECT a.id, a.name, a.email, count(DISTINCT t.id) AS tests, count(r.id) AS sheets
            FROM accounts a LEFT JOIN tests t ON t.owner_id = a.id LEFT JOIN results r ON r.test_id = t.id
            WHERE a.id != 0 GROUP BY a.id ORDER BY a.id DESC
        """).fetchall()

    def settings_page(status=200):
        return render_template("settings.html", account=g.account,
                               teachers=teachers() if g.is_admin else []), status

    @app.route("/sozlamalar", methods=["GET", "POST"])
    def profile():
        account = g.account
        if request.method == "POST":
            try:
                action = request.form.get("action")
                if action == "name":
                    name = clean_text(request.form.get("name", ""), "Ism", 2, 80)
                    with db() as connection:
                        connection.execute("UPDATE accounts SET name = ? WHERE id = ?", (name, account["id"]))
                    flash("Saqlandi.", "success")
                elif action == "password":
                    current = request.form.get("current", "")
                    if len(current) > 128 or not check_password_hash(account["password_hash"], current):
                        raise ValueError("Joriy parol xato.")
                    password = request.form.get("password", "")
                    validate_password(password)
                    password_hash = generate_password_hash(password)
                    with db() as connection:
                        changed = connection.execute("""
                            UPDATE accounts SET password_hash = ?, session_version = session_version + 1
                            WHERE id = ? AND session_version = ?
                        """, (password_hash, account["id"], account["session_version"]))
                        if not changed.rowcount:
                            raise ValueError("Sozlamalar boshqa oynada o‘zgargan. Qayta kiring.")
                        connection.execute("DELETE FROM password_resets WHERE account_id = ?", (account["id"],))
                    sign_in(db().execute("SELECT * FROM accounts WHERE id = ?", (account["id"],)).fetchone())
                    flash("Parol yangilandi.", "success")
            except ValueError as error:
                flash(str(error), "error")
            return redirect(url_for("profile"), 303)
        return settings_page()

    @app.post("/sozlamalar/oqituvchi")
    def create_teacher():
        if not g.is_admin:
            abort(403)
        try:
            name = clean_text(request.form.get("name", ""), "Ism", 2, 80)
            email = checked_email(request.form.get("email", ""))
            password = request.form.get("password", "")
            validate_password(password)
            with db() as connection:
                connection.execute("INSERT INTO accounts(name, email, password_hash) VALUES(?, ?, ?)",
                                   (name, email, generate_password_hash(password)))
        except ValueError as error:
            flash(str(error), "error")
            return settings_page(400)
        except sqlite3.IntegrityError:
            flash("Bu email bilan hisob allaqachon bor.", "error")
            return settings_page(409)
        flash(f"{name} uchun hisob ochildi. Email va parolni o‘qituvchiga bering.", "success")
        return redirect(url_for("profile", _anchor="oqituvchilar"), 303)

    @app.post("/chiqish")
    def logout():
        session.clear()
        return redirect(url_for("login"), 303)
