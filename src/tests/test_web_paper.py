import io
import json
import re
import sqlite3
from contextlib import closing

import cv2
import numpy as np
import pymupdf
import pytest

from src.web.app import create_app
from src.web.paper import WEIGHTS, bubble_center, field_blocks, iter_images
from src.web.store import connect


def csrf(client):
    with client.session_transaction() as session:
        return {"csrf": session["csrf"]}


def fill_blanks(pdf_bytes, count):
    with pymupdf.open(stream=pdf_bytes) as document:
        for page in document:
            for block in field_blocks(count):
                for row in block.traverse_bubbles:
                    page.draw_circle(bubble_center(row[0]), 6, fill=(0, 0, 0))
            if page.number == 1:
                double_mark = field_blocks(count)[0].traverse_bubbles[0][1]
                page.draw_circle(bubble_center(double_mark), 6, fill=(0, 0, 0))
        return document.tobytes()


def upload(client, path, data, name, field="scan", **fields):
    return client.post(path, data={**csrf(client), field: (io.BytesIO(data), name), **fields})


def version(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return re.search(r'name="version" value="([a-f0-9]+)"', response.get_data(as_text=True))[1]


def login(client, email="", password="test-password"):
    client.get("/kirish")
    response = client.post("/kirish", data={**csrf(client), "email": email, "password": password})
    if response.status_code == 303:
        client.get(response.location)
    return response


@pytest.mark.parametrize("count", [30, 90])
def test_scan_review_and_publish(tmp_path, count):
    app = create_app(tmp_path, "test-password", "test-secret")
    app.testing = True
    teacher = app.test_client()
    student = app.test_client()
    assert "Qog‘oz test." in student.get("/").get_data(as_text=True)
    assert student.get("/panel").status_code == 302
    assert teacher.get("/kirish").status_code == 200
    assert teacher.post("/kirish", data={"password": "test-password"}).status_code == 400
    assert teacher.post("/kirish", data={**csrf(teacher), "password": "test-password"}).status_code == 303
    assert teacher.get("/panel").status_code == 200

    group = teacher.post("/guruh/yangi", data={
        **csrf(teacher), "name": "Matematika", "students": "Ali Valiyev\nMadina Karimova",
    })
    assert group.status_code == 303
    assert teacher.get(group.location).status_code == 200
    data = {**csrf(teacher), "group_id": 1, "title": "Haftalik sinov", "question_count": count}
    numbered_key = "\n".join(f"{number}\tA" for number in range(1, count + 1))
    with pymupdf.open() as questions:
        questions.new_page()
        pdf = questions.tobytes()
    exam = teacher.post("/test/yangi", data={
        **data, "variant_label": ["A", "B"], "variant_key": [numbered_key, "B" * count],
        "variant_pdf": [(io.BytesIO(pdf), "savollar.pdf"), (io.BytesIO(), "")],
    })
    assert exam.status_code == 303
    path = exam.location
    assert teacher.get(path).status_code == 200
    assert teacher.get(f"{path}/savollar/A.pdf").data == pdf

    blanks = teacher.get(f"{path}/blankalar.pdf").data
    with pymupdf.open(stream=blanks) as document:
        assert len(document) == 2
        assert "Ali Valiyev" in document[0].get_text()
        assert "Variant B" in document[1].get_text()
    scan_receipt = upload(teacher, f"{path}/savollar", blanks, "questions.pdf", field="questions", variant="A")
    assert scan_receipt.status_code == 303
    assert teacher.get(f"{path}/savollar/A.pdf").data == blanks
    assert student.get(f"{path}/savollar/A.pdf").status_code == 302

    filled = fill_blanks(blanks, count)
    first, _second = iter_images(filled)
    height, width = first.shape
    corners = np.float32([(0, 0), (width, 0), (width, height), (0, height)])
    tilted = np.float32([(65, 30), (width - 45, 0), (width - 8, height - 26), (0, height - 78)])
    simulated_photo = cv2.warpPerspective(
        first, cv2.getPerspectiveTransform(corners, tilted), (width, height), borderValue=225,
    )
    success, photo = cv2.imencode(".jpg", cv2.rotate(simulated_photo, cv2.ROTATE_90_CLOCKWISE))
    assert success
    assert upload(teacher, f"{path}/skan", photo.tobytes(), "photo.jpg").status_code == 200
    batch = teacher.post(f"{path}/skan", data={**csrf(teacher), "scan": [
        (io.BytesIO(b"invalid"), "invalid.jpg"), (io.BytesIO(filled), "batch.pdf"),
    ]}).get_data(as_text=True)
    assert "invalid.jpg" in batch
    assert "avval skanerlangan" in batch
    assert "Tekshirish kerak" in batch

    db = connect(tmp_path / "omr.sqlite3")
    try:
        first, second = db.execute("SELECT * FROM papers ORDER BY student_id").fetchall()
        assert first["score"] == sum(WEIGHTS[count])
        assert json.loads(second["answers"]) == ["?"] + ["A"] * (count - 1)
        assert second["review_image"] is not None
        review = f"{path}/tekshiruv/{second['code']}"
        private = f"{path}/natija/{second['code']}"
        public = f"/natija/{second['result_token']}"
        teacher.post(f"{path}/elon", data=csrf(teacher))
        assert student.get(public).status_code == 404
        assert teacher.get(private).status_code == 404
        retry = teacher.post(f"{path}/varaq/{second['code']}/qayta", data=csrf(teacher))
        assert f"qayta={second['code']}#skanerlash" in retry.location
        assert "Qayta skanerlash" in teacher.get(retry.location).get_data(as_text=True)
        retry_fields = {"retry_code": second["code"]}
        invalid_retry = upload(teacher, f"{path}/skan", filled, "batch.pdf", **retry_fields)
        assert "bir sahifali" in invalid_retry.get_data(as_text=True)
        wrong_retry = upload(teacher, f"{path}/skan", photo.tobytes(), "other.jpg", **retry_fields)
        assert "tanlangan o‘quvchining blankasini" in wrong_retry.get_data(as_text=True)
        pending = db.execute("SELECT answers, review_image FROM papers WHERE code = ?", (second["code"],)).fetchone()
        assert tuple(pending) == (second["answers"], second["review_image"])
        with pymupdf.open(stream=filled) as document:
            document.select([1])
            reviewed = upload(teacher, f"{path}/skan", document.tobytes(), "retry.pdf", **retry_fields)
        assert "1 shubhali" in reviewed.get_data(as_text=True)
        review_version = version(teacher, review)
        assert teacher.get(f"{review}/surat").status_code == 200
        assert teacher.post(review, data={**csrf(teacher), "version": review_version, "q1": "B"}).status_code == 303
        row = db.execute("SELECT score, review_image FROM papers WHERE code = ?", (second["code"],)).fetchone()
        assert tuple(row) == (WEIGHTS[count][0], None)
        assert teacher.get(private).status_code == 200
        assert student.get(private).status_code == 302
        assert student.get(public).status_code == 404

        group_two = teacher.post("/guruh/yangi", data={**csrf(teacher), "name": "Ikkinchi guruh", "students": "Umida Rasulova"})
        assert group_two.status_code == 303
        second_exam = teacher.post("/test/yangi", data={**data, "group_id": 2, "keys": f"C: {'C' * count}"})
        wrong = upload(teacher, f"{second_exam.location}/skan", filled, "other-group.pdf")
        assert "boshqa testga tegishli" in wrong.get_data(as_text=True)
        assert db.execute("SELECT score FROM papers WHERE exam_id = 2").fetchone()[0] is None

        assert teacher.post(f"{path}/elon", data=csrf(teacher)).status_code == 303
        result = student.get(public)
        assert result.status_code == 200
        assert "Madina Karimova" in result.get_data(as_text=True)
        assert "Ali Valiyev" not in result.get_data(as_text=True)
        assert student.get(f"/natija/{second['code']}").status_code == 404
        assert re.search(r"/natija/", teacher.get(f"{path}/natijalar.csv").get_data(as_text=True))
        assert teacher.post(f"{path}/elon", data={**csrf(teacher), "action": "reopen"}).status_code == 303
        assert student.get(public).status_code == 404
    finally:
        db.close()


def test_manual_entry_and_key_correction(tmp_path):
    app = create_app(tmp_path, "test-password", "test-secret")
    app.testing = True
    teacher = app.test_client()
    assert login(teacher).status_code == 303
    teacher.post("/guruh/yangi", data={**csrf(teacher), "name": "7-A", "students": "Sardor Umarov"})
    exam = teacher.post("/test/yangi", data={
        **csrf(teacher), "group_id": 1, "title": "Matematika", "question_count": 30,
        "variant_label": "A", "variant_key": "A" * 30,
    })
    assert exam.status_code == 303
    path = exam.location
    db = connect(tmp_path / "omr.sqlite3")
    try:
        code = db.execute("SELECT code FROM papers").fetchone()[0]
        review = f"{path}/tekshiruv/{code}"
        initial_version = version(teacher, review)
        teacher.post(review, data={**csrf(teacher), "version": initial_version, "q1": "B", "q2": "A"})
        assert db.execute("SELECT score FROM papers").fetchone()[0] == 10
        teacher.post(review, data={**csrf(teacher), "version": initial_version, "q1": "blank"})
        assert json.loads(db.execute("SELECT answers FROM papers").fetchone()[0])[:2] == ["B", "A"]

        edit = f"{path}/kalit/A"
        key_version = version(teacher, edit)
        changed = teacher.post(edit, data={**csrf(teacher), "version": key_version, "variant_key": "B" + "A" * 29})
        assert changed.status_code == 303
        assert db.execute("SELECT score FROM papers").fetchone()[0] == 20
        stale = teacher.post(edit, data={**csrf(teacher), "version": key_version, "variant_key": "A" * 30}, follow_redirects=True)
        assert stale.status_code == 200
        assert "boshqa oynada" in stale.get_data(as_text=True)
        assert db.execute("SELECT score FROM papers").fetchone()[0] == 20
        teacher.post(f"{path}/elon", data=csrf(teacher))
        assert "Kalitni saqlash" not in teacher.get(edit).get_data(as_text=True)
        assert teacher.get(review).status_code == 302
    finally:
        db.close()


def add_account(admin, client, email, name="Dilshod Karimov"):
    created = admin.post("/boshqaruv/foydalanuvchi", data={
        **csrf(admin), "name": name, "email": email, "password": "test-local-password",
    })
    assert created.status_code == 303
    assert login(client, email, "test-local-password").location == "/panel"
    return created.location


def test_accounts_demo_and_private_data(tmp_path):
    app = create_app(tmp_path, "test-password", admin_email="admin@example.test")
    app.testing = True
    admin = app.test_client()
    assert login(admin, "admin@example.test").status_code == 303
    owner = app.test_client()
    assert owner.get("/royxatdan-otish").location == "/kirish"
    assert owner.post("/royxatdan-otish", data={"email": "teacher@example.test"}).location == "/kirish"
    assert owner.post("/boshqaruv/foydalanuvchi", data={"email": "teacher@example.test"}).location == "/kirish"
    workspace = add_account(admin, owner, "teacher@example.test")
    assert "Baholash markazi" in owner.get("/panel").get_data(as_text=True)
    assert owner.get(workspace).status_code == 403
    assert owner.post("/boshqaruv/foydalanuvchi", data=csrf(owner)).status_code == 403
    duplicate = admin.post("/boshqaruv/foydalanuvchi", data={
        **csrf(admin), "email": "TEACHER@example.test", "name": "Boshqa ism", "password": "test-local-password",
    })
    assert duplicate.status_code == 409
    assert "Bu email bilan hisob ochilgan." in duplicate.get_data(as_text=True)
    demo = owner.post("/namuna", data=csrf(owner))
    assert demo.status_code == 303
    path = demo.location.split("#")[0]
    assert owner.post("/namuna", data=csrf(owner)).location == demo.location
    assert owner.get(f"{path}/namuna.png").mimetype == "image/png"
    result = owner.post(f"{path}/namuna", data=csrf(owner), follow_redirects=True).get_data(as_text=True)
    assert "Namuna baholandi · 8 / 10 ball." in result
    assert "9-savol" in owner.get(f"{path}/tahlil").get_data(as_text=True)
    details = admin.get(workspace).get_data(as_text=True)
    assert "Matematika · namuna" in details and "Namuna guruhi" in details
    assert "Matematika · namuna" in admin.get("/testlar").get_data(as_text=True)
    assert "Namuna guruhi" in admin.get("/guruhlar").get_data(as_text=True)
    assert "Namuna o‘quvchi 1" in admin.get("/guruh/1").get_data(as_text=True)
    assert admin.post("/guruh/1", data=csrf(admin)).status_code == 403
    assert admin.get(f"{path}/savollar/A.pdf").status_code == 200
    assert admin.get(f"{path}/tahlil").status_code == 200
    assert admin.post(f"{path}/elon", data=csrf(admin)).status_code == 403
    with closing(connect(tmp_path / "omr.sqlite3")) as db:
        code = db.execute("SELECT code FROM papers WHERE score IS NOT NULL").fetchone()[0]
    assert admin.get(f"{path}/natija/{code}").status_code == 200

    other = app.test_client()
    add_account(admin, other, "other@example.test", name="Ikkinchi o‘qituvchi")
    assert other.get(path).status_code == 404
    assert other.get(f"{path}/savollar/A.pdf").status_code == 404
    assert other.get(f"{path}/natija/{code}").status_code == 404
    assert other.get(f"/test/yangi?copy={path.rsplit('/', 1)[1]}").status_code == 404
    assert "Matematika · namuna" not in other.get("/panel").get_data(as_text=True)

    signed_in = owner.get_cookie("session").value
    restarted = create_app(tmp_path).test_client()
    restarted.set_cookie("session", signed_in)
    assert restarted.get(path).status_code == 200
    assert login(create_app(tmp_path).test_client(), "admin@example.test").status_code == 303


def test_import_copy_and_individual_packets(tmp_path):
    app = create_app(tmp_path, "test-password")
    app.testing = True
    admin = app.test_client()
    assert login(admin).status_code == 303
    client = app.test_client()
    add_account(admin, client, "teacher@example.test")
    roster = client.post("/guruh/yangi", data={
        **csrf(client), "name": "9-A", "continue": "1",
        "roster": (io.BytesIO("№,Ism,Familiya\n1,Ali,Valiyev\n2,Madina,Karimova".encode()), "guruh.csv"),
    })
    assert roster.location == "/test/yangi?group=1"
    assert "Madina Karimova" in client.get("/guruh/1").get_data(as_text=True)
    with pymupdf.open() as document:
        document.new_page().insert_text((40, 50), "Savollar PDF")
        pdf = document.tobytes()
    created = client.post("/test/yangi", data={
        **csrf(client), "title": "Mustaqil sinov", "group_id": "1", "question_count": "custom", "custom_count": "15",
        "variant_label": ["A", "B"], "variant_key": ["A" * 15, "B" * 15],
        "variant_pdf": [(io.BytesIO(pdf), "A.pdf"), (io.BytesIO(pdf), "B.pdf")],
    })
    assert created.status_code == 303
    path = created.location
    db = connect(tmp_path / "omr.sqlite3")
    try:
        sample = db.execute("SELECT code, student_id FROM papers ORDER BY student_id LIMIT 1").fetchone()
        assert client.post(f"{path}/varaq/{sample['code']}/variant", data={**csrf(client), "variant": "B"}).status_code == 303
        new = db.execute("SELECT code, variant FROM papers WHERE exam_id = 1 AND student_id = ?", (sample["student_id"],)).fetchone()
        assert new["variant"] == "B" and new["code"] != sample["code"]
        assert client.get(f"{path}/blankalar.pdf?varaq={sample['code']}").status_code == 404
        response = client.get(f"{path}/blankalar.pdf?varaq={new['code']}&paket=1")
        with pymupdf.open(stream=response.data) as packet:
            assert len(packet) == 2
            assert "Savollar PDF" in packet[0].get_text()
            assert "Variant B" in packet[1].get_text()
        copied = client.post("/test/yangi", data={
            **csrf(client), "copy": 1, "copy_pdf": 1, "title": "Ikkinchi sinov", "group_id": 1,
            "question_count": "custom", "custom_count": 15, "variant_label": "B", "variant_key": "B" * 15,
        })
        assert copied.status_code == 303
        assert client.get(f"{copied.location}/savollar/B.pdf").data == pdf
    finally:
        db.close()


def test_legacy_data_stays_in_admin_workspace(tmp_path):
    path = tmp_path / "omr.sqlite3"
    with sqlite3.connect(path) as legacy:
        legacy.executescript("""
            CREATE TABLE groups(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
            CREATE TABLE exams(
                id INTEGER PRIMARY KEY, group_id INTEGER REFERENCES groups(id), title TEXT NOT NULL,
                question_count INTEGER CHECK(question_count IN (30, 90)), created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                published INTEGER DEFAULT 0
            );
            INSERT INTO groups VALUES(41, 'Eski guruh');
            INSERT INTO exams(id, group_id, title, question_count) VALUES(54, 41, 'Eski test', 30);
        """)
    app = create_app(tmp_path, "test-password")
    admin = app.test_client()
    assert login(admin).status_code == 303
    outsider = app.test_client()
    add_account(admin, outsider, "outsider@example.test")
    assert outsider.get("/test/54").status_code == 404
    assert "Eski test" in admin.get("/test/54").get_data(as_text=True)
    assert "Eski guruh" in admin.get("/boshqaruv/foydalanuvchi/0").get_data(as_text=True)
