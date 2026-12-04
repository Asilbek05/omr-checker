import csv
import json
import re
import sqlite3
from secrets import token_hex, token_urlsafe

from .paper import score


MAX_STUDENTS = 240
MAX_VARIANTS = 240
GROUP_TABLE = """
CREATE TABLE IF NOT EXISTS {table} (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    owner_id INTEGER NOT NULL DEFAULT 0 REFERENCES accounts(id),
    archived INTEGER NOT NULL DEFAULT 0 CHECK(archived IN (0, 1)),
    UNIQUE (owner_id, name)
)"""
EXAM_TABLE = """
CREATE TABLE IF NOT EXISTS {table} (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    title TEXT NOT NULL,
    question_count INTEGER NOT NULL CHECK(question_count BETWEEN 5 AND 60 OR question_count = 90),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    published INTEGER NOT NULL DEFAULT 0 CHECK(published IN (0, 1))
)"""
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    session_version INTEGER NOT NULL DEFAULT 0,
    demo_exam_id INTEGER
);
INSERT OR IGNORE INTO accounts(id, name, email, password_hash)
VALUES(0, 'O‘qituvchi', '', '');
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS password_resets (
    account_id INTEGER PRIMARY KEY REFERENCES accounts(id) ON DELETE CASCADE,
    token_hash TEXT NOT NULL UNIQUE,
    expires_at INTEGER NOT NULL
);
{GROUP_TABLE.format(table='groups')};
CREATE TABLE IF NOT EXISTS students (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES groups(id),
    name TEXT NOT NULL
);
{EXAM_TABLE.format(table='exams')};
CREATE TABLE IF NOT EXISTS variants (
    exam_id INTEGER NOT NULL REFERENCES exams(id),
    label TEXT NOT NULL,
    answer_key TEXT NOT NULL,
    PRIMARY KEY (exam_id, label)
);
CREATE TABLE IF NOT EXISTS question_files (
    exam_id INTEGER NOT NULL,
    variant TEXT NOT NULL,
    pdf BLOB NOT NULL,
    PRIMARY KEY (exam_id, variant),
    FOREIGN KEY (exam_id, variant) REFERENCES variants(exam_id, label)
);
CREATE TABLE IF NOT EXISTS papers (
    code TEXT PRIMARY KEY,
    result_token TEXT NOT NULL UNIQUE,
    exam_id INTEGER NOT NULL REFERENCES exams(id),
    student_id INTEGER NOT NULL REFERENCES students(id),
    variant TEXT NOT NULL,
    answers TEXT,
    score INTEGER,
    review_image BLOB,
    FOREIGN KEY (exam_id, variant) REFERENCES variants(exam_id, label),
    UNIQUE (exam_id, student_id)
);
"""

PAPERS = """
SELECT p.code, p.result_token, p.exam_id, p.variant, p.answers, p.score,
       s.name AS student_name, v.answer_key
FROM papers p
JOIN students s ON s.id = p.student_id
JOIN variants v ON v.exam_id = p.exam_id AND v.label = p.variant
"""


def connect(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db(path):
    db = connect(path)
    try:
        db.executescript(SCHEMA)
        columns = {column["name"] for column in db.execute("PRAGMA table_info(groups)")}
        exam_sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'exams'").fetchone()[0]
        if "owner_id" not in columns or "BETWEEN 5 AND 60" not in exam_sql:
            migrate_tables(db, "owner_id" not in columns, "BETWEEN 5 AND 60" not in exam_sql)
        with db:
            db.execute("CREATE INDEX IF NOT EXISTS students_group ON students(group_id)")
            db.execute("CREATE INDEX IF NOT EXISTS exams_group ON exams(group_id)")
    finally:
        db.close()


def migrate_tables(db, migrate_groups, migrate_exams):
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if migrate_groups:
                db.execute(GROUP_TABLE.format(table="groups_upgrade"))
                db.execute("INSERT INTO groups_upgrade(id, name) SELECT id, name FROM groups")
                db.execute("DROP TABLE groups")
                db.execute("ALTER TABLE groups_upgrade RENAME TO groups")
            if migrate_exams:
                db.execute(EXAM_TABLE.format(table="exams_upgrade"))
                db.execute("INSERT INTO exams_upgrade SELECT id, group_id, title, question_count, created_at, published FROM exams")
                db.execute("DROP TABLE exams")
                db.execute("ALTER TABLE exams_upgrade RENAME TO exams")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise RuntimeError("Bazadagi bog‘lanishlarni ko‘chirishda xato yuz berdi.")
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def ensure_setting(db, key, size):
    with db:
        db.execute("INSERT OR IGNORE INTO app_settings VALUES(?, ?)", (key, token_urlsafe(size)))
        return db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()[0]


def checked_title(raw, description):
    value = " ".join(raw.split())
    if not 2 <= len(value) <= 80:
        raise ValueError(f"{description} 2–80 belgidan iborat bo‘lsin.")
    return value


def parse_roster(raw):
    lines = [line for line in raw.lstrip("\ufeff").splitlines() if line.strip()]
    separator = next((char for char in "\t;," if lines and char in lines[0]), None)
    rows = list(csv.reader(lines, delimiter=separator)) if separator else [[line] for line in lines]
    names = []
    if rows:
        headings = [re.sub(r"[\W_]", "", value.casefold()) for value in rows[0]]
        name_columns = [index for index, title in enumerate(headings) if title in {
            "ism", "familiya", "fish", "fio", "ismfamiliya", "familiyaism", "oquvchi", "fullname", "name",
        }]
        if name_columns:
            rows = [[row[index] for index in name_columns if index < len(row)] for row in rows[1:]]
        for row in rows:
            fields = row[1:] if len(row) > 1 and row[0].strip().isdigit() else row
            name = " ".join(" ".join(fields).split())
            if name:
                names.append(name)
    if not 1 <= len(names) <= MAX_STUDENTS or any(len(name) > 100 for name in names):
        raise ValueError(f"1–{MAX_STUDENTS} ism kiriting. Har bir ism 100 belgigacha.")
    return names


def parse_key(raw, question_count):
    key = re.sub(r"[\s,;]+", "", raw.upper())
    if not re.fullmatch(r"[ABCD]+", key):
        key = ""
        for index, line in enumerate(raw.upper().strip().splitlines(), 1):
            match = re.fullmatch(r"\s*Q?(\d{1,3})[\s.,;:)-]+([ABCD])\s*", line)
            if not match or int(match[1]) != index:
                raise ValueError("Javoblarni A–D harflarida yozing, raqamlangan ro‘yxatni 1 dan boshlang.")
            key += match[2]
    if len(key) != question_count:
        raise ValueError(f"{question_count} ta javob kerak, {len(key)} ta kiritildi.")
    return key


def parse_variants(rows, question_count):
    variants = {}
    for raw_label, raw_key in rows:
        label = raw_label.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{1,10}", label):
            raise ValueError("Variant kodi 1–10 ta lotin harfi yoki raqamdan iborat bo‘lsin.")
        if label in variants:
            raise ValueError(f"{label} varianti bir marta kiritilishi kerak.")
        try:
            variants[label] = parse_key(raw_key, question_count)
        except ValueError as error:
            raise ValueError(f"{label} varianti. {error}") from error
    if not 1 <= len(variants) <= MAX_VARIANTS:
        raise ValueError(f"1–{MAX_VARIANTS} ta variant kiriting.")
    return variants


def create_exam(db, group_id, title, question_count, variants, question_pdfs, owner_id=0):
    with db:
        db.execute("BEGIN IMMEDIATE")
        return insert_exam(db, group_id, title, question_count, variants, question_pdfs, owner_id)


def insert_exam(db, group_id, title, question_count, variants, question_pdfs, owner_id):
    students = db.execute("""
        SELECT s.id FROM students s JOIN groups g ON g.id = s.group_id
        WHERE g.id = ? AND g.owner_id = ? AND g.archived = 0 ORDER BY s.id
    """, (group_id, owner_id)).fetchall()
    if not students:
        raise ValueError("O‘quvchilari bor faol guruhni tanlang.")
    if len(variants) > len(students):
        raise ValueError("Variantlar soni guruhdagi o‘quvchilar sonidan oshmasin.")
    exam_id = db.execute(
        "INSERT INTO exams(group_id, title, question_count) VALUES(?, ?, ?)",
        (group_id, title, question_count),
    ).lastrowid
    db.executemany(
        "INSERT INTO variants VALUES(?, ?, ?)",
        [(exam_id, label, key) for label, key in variants.items()],
    )
    db.executemany(
        "INSERT INTO question_files VALUES(?, ?, ?)",
        [(exam_id, label, pdf) for label, pdf in question_pdfs.items()],
    )
    labels = tuple(variants)
    db.executemany(
        "INSERT INTO papers(code, result_token, exam_id, student_id, variant) VALUES(?, ?, ?, ?, ?)",
        [(token_hex(12), token_urlsafe(24), exam_id, row["id"], labels[index % len(labels)])
         for index, row in enumerate(students)],
    )
    return exam_id


def save_scan(db, exam_id, scan, retry=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        paper = db.execute(
            PAPERS + "WHERE p.exam_id = ? AND p.code = ?", (exam_id, scan.code)
        ).fetchone()
        if paper is None:
            return None, "wrong_exam", None
        published = db.execute("SELECT published FROM exams WHERE id = ?", (exam_id,)).fetchone()[0]
        if published:
            return paper, "closed", None
        if retry is not None and (paper["score"] is not None or paper["answers"] != retry["answers"]):
            return paper, "changed", paper["score"]
        if retry is None and paper["answers"] is not None:
            return paper, "duplicate", paper["score"]
        points = None if "?" in scan.answers else score(scan.answers, paper["answer_key"])
        db.execute(
            "UPDATE papers SET answers = ?, score = ?, review_image = ? WHERE code = ?",
            (json.dumps(scan.answers), points, scan.preview, scan.code),
        )
        return paper, "review" if points is None else "graded", points
