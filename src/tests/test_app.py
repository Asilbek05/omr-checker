import io
import json
import zipfile
from contextlib import closing

import cv2
import numpy as np
import pymupdf
import pytest

from src.web.app import create_app
from src.web.grading import parse_key
from src.web.sheet import OPTIONS, digit_positions, question_positions, variant_positions
from src.web.store import connect


def csrf(client):
    with client.session_transaction() as session:
        return {"csrf": session["csrf"]}


def login(client, email="", password="admin-password"):
    client.get("/kirish")
    response = client.post("/kirish", data={**csrf(client), "email": email, "password": password})
    assert response.status_code == 303
    client.get("/")


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path, "admin-password", "test-secret")
    app.testing = True
    return app


@pytest.fixture
def teacher(app):
    client = app.test_client()
    login(client)
    return client


def create_test(client, count=30, key="", variants=1, **fields):
    data = {**csrf(client), "title": "Algebra", "class_name": "9-A", "count": count, "variants": variants, **fields}
    if isinstance(key, dict):
        data.update({f"key_{label}": value for label, value in key.items()})
    else:
        data["key_A"] = key
    response = client.post("/test/yangi", data=data)
    assert response.status_code == 303, response.get_data(as_text=True)
    return int(response.location.split("/")[2].split("?")[0])


def mark(pdf, count, variants, answers, number=None, variant=None, scribble=None):
    """Blankani o‘quvchi kabi bo‘yaydi."""
    with pymupdf.open(stream=pdf) as document:
        page = document[0]
        positions, _, _ = question_positions(count)
        centers = [row[OPTIONS.index(answer)] for row, answer in zip(positions, answers) if answer in OPTIONS]
        if number is not None:
            tens, units = divmod(number, 10)
            centers += [digit_positions()[0][tens], digit_positions()[1][units]]
        if variant:
            centers.append(variant_positions(len(variants))[variants.index(variant)])
        for x, y in centers:
            page.draw_oval(pymupdf.Rect(x - 5, y - 4.6, x + 5.2, y + 5), color=None, fill=(0.08, 0.08, 0.1))
        if scribble:
            page.insert_text((70, 116), scribble, fontsize=16, color=(0.1, 0.1, 0.35))
        return document.tobytes()


def photo(pdf, seed=0, dpi=140):
    """Telefon suratiga o‘xshatish: qiyshayish, soya, shovqin, JPEG."""
    rng = np.random.default_rng(seed)
    with pymupdf.open(stream=pdf) as document:
        pix = document[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    image = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
    h, w = image.shape
    canvas_w, canvas_h = int(w * 1.3), int(h * 1.3)
    source = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    jitter = rng.uniform(-0.05, 0.05, (4, 2)) * [w, h]
    target = (source + [(canvas_w - w) / 2, (canvas_h - h) / 2] + jitter).astype(np.float32)
    warped = cv2.warpPerspective(image, cv2.getPerspectiveTransform(source, target), (canvas_w, canvas_h), borderValue=80)
    light = np.linspace(1, 0.65, canvas_w)[None, :]
    noisy = warped * light + rng.normal(0, 5, warped.shape)
    return cv2.imencode(".jpg", np.clip(noisy, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 75])[1].tobytes()


def blank(client, test_id):
    response = client.get(f"/test/{test_id}/blanka.pdf")
    assert response.status_code == 200 and response.data.startswith(b"%PDF-")
    return response.data


def scan(client, data, test_id=None, name="varaq.jpg"):
    form = {**csrf(client), "file": (io.BytesIO(data), name)}
    if test_id:
        form["test"] = test_id
    response = client.post("/skan", data=form, headers={"Accept": "application/json"})
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()["items"]


def rows(tmp_path, test_id):
    with closing(connect(tmp_path / "omr.sqlite3")) as db:
        return db.execute("SELECT * FROM results WHERE test_id = ? ORDER BY id", (test_id,)).fetchall()


def test_scan_without_roster_learns_names(teacher, tmp_path):
    key = "ABCD" * 7 + "AB"
    test_id = create_test(teacher, 30, key)
    assert "Algebra" in teacher.get(f"/test/{test_id}").get_data(as_text=True)
    pdf = blank(teacher, test_id)

    answers = "B" + key[1:27] + "C--"
    first = scan(teacher, photo(mark(pdf, 30, "A", answers, number=7, scribble="Ali Valiyev")))
    assert len(first) == 1 and first[0]["status"] == "ok", first
    assert first[0]["result"]["percent"] == round(100 * 26 / 30)
    assert first[0]["result"]["name"] == "" and first[0]["result"]["number"] == 7

    result_id = first[0]["result"]["id"]
    page = teacher.get(f"/natija/{result_id}")
    assert page.status_code == 200
    assert teacher.get(f"/natija/{result_id}/varaq.jpg").data[:2] == b"\xff\xd8"
    assert teacher.get(f"/natija/{result_id}/ism.jpg").data[:2] == b"\xff\xd8"
    saved = teacher.post(f"/natija/{result_id}", data={**csrf(teacher), "name": "Ali Valiyev", "number": "7"})
    assert saved.status_code == 303

    # Keyingi testda shu sinf va raqam uchun ism o‘zi qo‘yiladi.
    second_test = create_test(teacher, 30, key)
    second = scan(teacher, photo(mark(blank(teacher, second_test), 30, "A", key, number=7), seed=3))
    assert second[0]["status"] == "ok" and second[0]["result"]["name"] == "Ali Valiyev"
    assert second[0]["result"]["name_image"] is None  # ism yozilmagan varaq
    assert teacher.get(f"/natija/{second[0]['result']['id']}/ism.jpg").status_code == 404
    assert second[0]["result"]["percent"] == 100

    # Bir xil fayl ikkinchi marta yuklansa, takror qo‘shilmaydi.
    data = photo(mark(pdf, 30, "A", key, number=12), seed=5)
    assert scan(teacher, data)[0]["status"] == "ok"
    assert scan(teacher, data)[0]["status"] == "duplicate"
    assert len(rows(tmp_path, test_id)) == 2

    fragment = teacher.get(f"/test/{test_id}/natijalar").get_data(as_text=True)
    assert "Ali Valiyev" in fragment and "Natijalar" in fragment

    export = teacher.get(f"/test/{test_id}/natijalar.xlsx")
    with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
    assert "Ali Valiyev" in sheet and "<v>26</v>" in sheet


def test_new_photo_of_same_sheet_updates_result(teacher, tmp_path):
    key = "ABCD" * 5
    test_id = create_test(teacher, 20, key)
    sheet = mark(blank(teacher, test_id), 20, "A", key[:-1] + "A", number=4, scribble="Madina")
    assert scan(teacher, photo(sheet, seed=1))[0]["status"] == "ok"
    again = scan(teacher, photo(sheet, seed=2))
    assert again[0]["status"] == "updated"
    assert len(rows(tmp_path, test_id)) == 1

    # Boshqa o‘quvchi xato bilan shu raqamni bo‘yasa, alohida qator bo‘ladi.
    other = mark(blank(teacher, test_id), 20, "A", "DCBA" * 5, number=4, scribble="Bobur")
    assert scan(teacher, photo(other, seed=3))[0]["status"] == "ok"
    assert len(rows(tmp_path, test_id)) == 2
    assert "Bu raqam bir necha varaqda" in teacher.get(f"/test/{test_id}").get_data(as_text=True)


def test_variants_dtm_and_manual_review(teacher, tmp_path):
    keys = {"A": "A" * 90, "B": "BCDA" * 22 + "BC"}
    test_id = create_test(teacher, 90, keys, variants=2, dtm="1")
    pdf = blank(teacher, test_id)

    graded = scan(teacher, photo(mark(pdf, 90, "AB", keys["B"], number=21, variant="B"), dpi=150))
    assert graded[0]["status"] == "ok"
    assert graded[0]["message"].startswith("189 / 189")

    # Variant bo‘yalmagan varaq tekshiruvga tushadi.
    answers = keys["A"][:30] + "-" * 60
    pending = scan(teacher, photo(mark(pdf, 90, "AB", answers, number=22), seed=4, dpi=150))
    assert pending[0]["status"] == "review" and pending[0]["message"] == "Variant belgilanmagan"
    result_id = pending[0]["result"]["id"]
    teacher.get(f"/natija/{result_id}")
    saved = teacher.post(f"/natija/{result_id}", data={**csrf(teacher), "variant": "A", "name": "", "number": "22", "q31": "A"})
    assert saved.status_code == 303
    row = rows(tmp_path, test_id)[-1]
    assert row["variant"] == "A" and row["answers"][30] == "A" and row["checked"] == 1
    page = teacher.get(f"/test/{test_id}").get_data(as_text=True)
    assert "36,1" in page  # 30 × 1,1 + 1 × 3,1


def test_key_later_and_key_from_sheet(teacher, tmp_path):
    test_id = create_test(teacher, 25)
    page = teacher.get(f"/test/{test_id}").get_data(as_text=True)
    assert "Kalit kiritilmagan" in page
    key = "DCBA" * 6 + "D"
    pdf = blank(teacher, test_id)
    item = scan(teacher, photo(mark(pdf, 25, "A", key, number=3)))[0]
    assert item["status"] == "nokey"

    read = teacher.post("/kalit-skan", data={**csrf(teacher), "count": 25, "file": (io.BytesIO(photo(mark(pdf, 25, "A", key))), "kalit.jpg")},
                        headers={"Accept": "application/json"})
    assert read.get_json() == {"key": key, "unclear": 0}
    wrong_count = teacher.post("/kalit-skan", data={**csrf(teacher), "count": 30, "file": (io.BytesIO(photo(mark(pdf, 25, "A", key))), "kalit.jpg")},
                               headers={"Accept": "application/json"})
    assert wrong_count.status_code == 422 and "25 savollik" in wrong_count.get_json()["error"]

    edit = teacher.post(f"/test/{test_id}/tahrir", data={**csrf(teacher), "title": "Algebra", "class_name": "9-A",
                                                         "count": 40, "variants": 3, "key_A": " ".join(key)})
    assert edit.status_code == 303
    with closing(connect(tmp_path / "omr.sqlite3")) as db:
        test = db.execute("SELECT * FROM tests WHERE id = ?", (test_id,)).fetchone()
    assert test["question_count"] == 25 and test["variants"] == "A"  # skanerlangandan keyin qulflanadi
    assert json.loads(test["keys"]) == {"A": key}
    assert "100%" in teacher.get(f"/test/{test_id}").get_data(as_text=True)


def test_teachers_are_isolated(app, teacher, tmp_path):
    assert teacher.post("/sozlamalar/oqituvchi", data={
        **csrf(teacher), "name": "Nodira Qodirova", "email": "nodira@example.test", "password": "nodira-password",
    }).status_code == 303
    test_id = create_test(teacher, 10, "ABCDABCDAB")
    sheet = photo(mark(blank(teacher, test_id), 10, "A", "ABCDABCDAB"))

    other = app.test_client()
    login(other, "nodira@example.test", "nodira-password")
    assert other.get(f"/test/{test_id}").status_code == 404
    assert other.get(f"/test/{test_id}/blanka.pdf").status_code == 404
    assert scan(other, sheet)[0]["message"] == "Bu varaq sizning testlaringizga tegishli emas."
    result = scan(teacher, sheet)[0]["result"]
    assert other.get(f"/natija/{result['id']}").status_code == 404
    assert other.post(f"/test/{test_id}/ochirish", data=csrf(other)).status_code == 404
    assert "Nodira Qodirova" in teacher.get("/sozlamalar").get_data(as_text=True)
    assert "O‘qituvchilar" not in other.get("/sozlamalar").get_data(as_text=True)
    assert other.post("/sozlamalar/oqituvchi", data={**csrf(other), "name": "X", "email": "x@x.uz", "password": "12345678"}).status_code == 403


def test_bad_uploads_and_delete(teacher, tmp_path):
    test_id = create_test(teacher, 10, "ABCDABCDAB")
    assert scan(teacher, b"not an image", name="x.txt")[0]["status"] == "error"
    white = cv2.imencode(".png", np.full((1200, 900), 255, np.uint8))[1].tobytes()
    assert "burchak" in scan(teacher, white)[0]["message"]
    assert teacher.post("/skan", data={"file": (io.BytesIO(white), "a.png")}).status_code == 400  # CSRF
    assert teacher.get("/").status_code == 200
    assert teacher.post(f"/test/{test_id}/ochirish", data=csrf(teacher)).status_code == 303
    assert teacher.get(f"/test/{test_id}").status_code == 404


def test_parse_key():
    assert parse_key("abcd", 4) == "ABCD"
    assert parse_key("A, b ; C d", 6) == "ABCD--"
    assert parse_key("1A\n2) C\n4-D", 4) == "AC-D"
    assert parse_key("", 3) == "---"
    with pytest.raises(ValueError):
        parse_key("ABCDE", 5)
    with pytest.raises(ValueError):
        parse_key("ABCD", 3)
    with pytest.raises(ValueError):
        parse_key("7A", 5)
