from contextlib import closing
from hashlib import sha256
from queue import Empty, Queue
from urllib.parse import urlsplit

import pytest

from src.web import accounts, reset_mail
from src.web.app import create_app
from src.web.store import connect


EMAIL = "teacher@example.test"
OLD_PASSWORD = "original-password"
NEW_PASSWORD = "replacement-password"
PUBLIC_ORIGIN = "https://checker.example.test"


def csrf(client):
    with client.session_transaction() as session:
        return {"csrf": session["csrf"]}


def sign_in_teacher(app, client):
    admin = app.test_client()
    admin.get("/kirish")
    admin.post("/kirish", data={**csrf(admin), "password": "admin-password"}, follow_redirects=True)
    assert admin.post("/boshqaruv/foydalanuvchi", data={
        **csrf(admin), "name": "Sinov o‘qituvchisi", "email": EMAIL, "password": OLD_PASSWORD,
    }).status_code == 303
    client.get("/kirish")
    return client.post("/kirish", data={**csrf(client), "email": EMAIL, "password": OLD_PASSWORD})


@pytest.fixture
def sent_messages(monkeypatch):
    messages = Queue()
    monkeypatch.setenv("OMR_PUBLIC_URL", PUBLIC_ORIGIN)
    monkeypatch.setenv("OMR_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("OMR_SMTP_PORT", "587")
    monkeypatch.setenv("OMR_SMTP_SECURITY", "starttls")
    monkeypatch.setenv("OMR_SMTP_FROM", "checker@example.test")
    monkeypatch.setenv("OMR_SMTP_USER", "test-sender")
    monkeypatch.setenv("OMR_SMTP_PASSWORD", "test-mail-password")

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("smtp.example.test", 587, 8)
            self.encrypted = False

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def starttls(self, *, context):
            assert context.check_hostname
            self.encrypted = True

        def login(self, user, password):
            assert self.encrypted
            assert (user, password) == ("test-sender", "test-mail-password")

        def send_message(self, message):
            assert self.encrypted
            messages.put(message)

    monkeypatch.setattr(reset_mail.smtplib, "SMTP", FakeSMTP)
    return messages


def request_reset(client, email=EMAIL):
    client.get("/parolni-tiklash")
    return client.post("/parolni-tiklash", data={**csrf(client), "email": email},
                       follow_redirects=True).get_data(as_text=True)


def emailed_reset_path(sent_messages):
    message = sent_messages.get(timeout=3)
    assert message["To"] == EMAIL
    link = next(line for line in message.get_content().splitlines() if line.startswith("https://"))
    assert link.startswith(f"{PUBLIC_ORIGIN}/parolni-yangilash/")
    return urlsplit(link).path


def test_email_password_reset_is_private_and_single_use(tmp_path, sent_messages):
    app = create_app(tmp_path, "admin-password")
    app.testing = True
    owner = app.test_client()
    guest = app.test_client()

    assert sign_in_teacher(app, owner).location == "/panel"
    unknown_response = request_reset(guest, "unknown@example.test")
    assert accounts.RESET_NOTICE in unknown_response
    with pytest.raises(Empty):
        sent_messages.get(timeout=0.05)

    response = request_reset(guest)
    assert response == unknown_response
    path = emailed_reset_path(sent_messages)
    token = path.rsplit("/", 1)[-1]
    assert token not in response
    with closing(connect(tmp_path / "omr.sqlite3")) as db:
        assert db.execute("SELECT token_hash FROM password_resets").fetchone()[0] == sha256(token.encode()).hexdigest()

    # Email security scanners and reloads may open the link before the user.
    assert guest.get(path).status_code == 200
    assert guest.get(path).status_code == 200
    invalid = guest.post(path, data={**csrf(guest), "password": NEW_PASSWORD, "confirm_password": "different"})
    assert "Parollar mos kelmadi." in invalid.get_data(as_text=True)

    result = guest.post(path, data={**csrf(guest), "password": NEW_PASSWORD, "confirm_password": NEW_PASSWORD})
    assert (result.status_code, result.location) == (303, "/kirish")
    assert guest.get(path).status_code == 400
    assert guest.get("/panel").status_code == 302
    assert owner.get("/panel").status_code == 302

    guest.get("/kirish")
    old_login = guest.post("/kirish", data={**csrf(guest), "email": EMAIL, "password": OLD_PASSWORD})
    assert old_login.status_code == 200
    new_login = guest.post("/kirish", data={**csrf(guest), "email": EMAIL, "password": NEW_PASSWORD})
    assert new_login.location == "/panel"


def test_resend_cooldown_and_expired_link(tmp_path, sent_messages, monkeypatch):
    now = [1000]
    monkeypatch.setattr(accounts, "time", lambda: now[0])
    app = create_app(tmp_path, "admin-password")
    owner = app.test_client()
    guest = app.test_client()

    sign_in_teacher(app, owner)
    request_reset(guest)
    first = emailed_reset_path(sent_messages)
    request_reset(guest)
    with pytest.raises(Empty):
        sent_messages.get(timeout=0.05)

    now[0] += accounts.RESET_RESEND_DELAY
    request_reset(guest)
    second = emailed_reset_path(sent_messages)
    assert first != second and guest.get(first).status_code == 400

    now[0] += accounts.RESET_LIFETIME
    assert guest.get(second).status_code == 400


def test_profile_password_change_revokes_pending_reset(tmp_path, sent_messages):
    app = create_app(tmp_path, "admin-password")
    owner = app.test_client()
    guest = app.test_client()
    sign_in_teacher(app, owner)
    request_reset(guest)
    path = emailed_reset_path(sent_messages)

    owner.get("/sozlamalar")
    changed = owner.post("/sozlamalar", data={
        **csrf(owner), "action": "password", "current": OLD_PASSWORD, "password": NEW_PASSWORD,
    })
    assert changed.status_code == 303
    assert guest.get(path).status_code == 400
    assert owner.get("/panel").status_code == 200


def test_reset_without_smtp_shows_configuration_state(tmp_path, monkeypatch):
    monkeypatch.delenv("OMR_SMTP_HOST", raising=False)
    app = create_app(tmp_path)
    response = app.test_client().get("/parolni-tiklash").get_data(as_text=True)
    assert "Email orqali tiklash hozircha sozlanmagan." in response
    assert "Havolani yuborish" not in response
