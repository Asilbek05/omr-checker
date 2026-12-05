import json
import sqlite3
from secrets import token_hex, token_urlsafe

from .grading import grade, is_complete


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    session_version INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO accounts(id, name, email, password_hash) VALUES(0, 'Admin', '', '');
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS password_resets (
    account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tests (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES accounts(id),
    token TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    class_name TEXT NOT NULL DEFAULT '',
    question_count INTEGER NOT NULL CHECK(question_count BETWEEN 1 AND 90),
    variants TEXT NOT NULL DEFAULT 'A',
    keys TEXT NOT NULL DEFAULT '{}',
    scoring TEXT NOT NULL DEFAULT 'simple' CHECK(scoring IN ('simple', 'dtm')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS tests_owner ON tests(owner_id);
CREATE TABLE IF NOT EXISTS results (
    id INTEGER PRIMARY KEY,
    test_id INTEGER NOT NULL REFERENCES tests(id) ON DELETE CASCADE,
    number INTEGER CHECK(number BETWEEN 1 AND 99),
    name TEXT NOT NULL DEFAULT '',
    variant TEXT,
    answers TEXT NOT NULL,
    checked INTEGER NOT NULL DEFAULT 0,
    name_image BLOB,
    sheet_image BLOB,
    image_hash TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS results_test ON results(test_id);
CREATE TABLE IF NOT EXISTS roster (
    owner_id INTEGER NOT NULL,
    class_name TEXT NOT NULL,
    number INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (owner_id, class_name, number)
);
"""

RESULT_COLUMNS = "id, test_id, number, name, variant, answers, checked, created_at, name_image IS NOT NULL AS has_name_image"


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db(path):
    db = connect(path)
    try:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
    finally:
        db.close()


def ensure_setting(db, key, size):
    with db:
        db.execute("INSERT OR IGNORE INTO app_settings VALUES(?, ?)", (key, token_urlsafe(size)))
        return db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()[0]


def clean_text(raw, label, minimum=1, maximum=80):
    value = " ".join((raw or "").split())
    if not minimum <= len(value) <= maximum:
        if minimum:
            raise ValueError(f"{label} {minimum}–{maximum} belgidan iborat bo‘lsin.")
        raise ValueError(f"{label} {maximum} belgidan oshmasin.")
    return value


def new_token():
    return token_hex(6)


def test_keys(test):
    return json.loads(test["keys"])


def evaluate(test, result):
    """Natija holati va bali: 'ok', 'review' (tekshirish kerak) yoki 'nokey' (kalit to‘liq emas)."""
    count = test["question_count"]
    variant = result["variant"]
    key = test_keys(test).get(variant or "", "")
    complete = is_complete(key, count)
    needs_review = variant is None or "?" in result["answers"]
    status = "review" if needs_review else "ok" if complete else "nokey"
    return {
        "status": status,
        "grade": grade(result["answers"], key, test["scoring"]) if complete and not needs_review else None,
        "key": key if complete else None,
    }


def remember_name(db, owner_id, class_name, number, name):
    if number is None:
        return
    if name:
        db.execute("""
            INSERT INTO roster(owner_id, class_name, number, name) VALUES (?, ?, ?, ?)
            ON CONFLICT(owner_id, class_name, number) DO UPDATE SET name = excluded.name
        """, (owner_id, class_name, number, name))
    else:
        db.execute("DELETE FROM roster WHERE owner_id = ? AND class_name = ? AND number = ?",
                   (owner_id, class_name, number))


def known_name(db, owner_id, class_name, number):
    if number is None:
        return ""
    row = db.execute("SELECT name FROM roster WHERE owner_id = ? AND class_name = ? AND number = ?",
                     (owner_id, class_name, number)).fetchone()
    return row[0] if row else ""
