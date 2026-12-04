import io
import re
from dataclasses import dataclass
from functools import lru_cache
from math import ceil
from types import SimpleNamespace

import cv2
import pymupdf as fitz
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from src.core import ImageInstanceOps
from src.defaults import CONFIG_DEFAULTS
from src.template import FieldBlock


OPTIONS = "ABCD"
WEIGHTS = {30: (10,) * 30, 90: (11,) * 30 + (31,) * 30 + (21,) * 30}
PAGE_SIZE = (595, 842)
SCALE = 2
SCAN_SIZE = tuple(side * SCALE for side in PAGE_SIZE)
SAMPLE_SIZE = 12
MARKER_SIZE = 23
MARKERS = ((25, 25), (547, 25), (547, 794), (25, 794))
QR_RECT = (453, 54, 538, 139)
MARKER_DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
CODE_PATTERN = re.compile(r"OMR1:([0-9a-f]{24})\Z")
MAX_PAGES = 60
QUESTION_PDF_LIMIT = 8 * 1024 * 1024


class ScanError(ValueError):
    pass


@dataclass(frozen=True)
class Scan:
    code: str
    answers: tuple[str, ...]
    preview: bytes | None


def questions_supported(count):
    return count == 90 or count is not None and 5 <= count <= 60


def weights(count):
    return WEIGHTS[90] if count == 90 else (10,) * count


@lru_cache(maxsize=20)
def field_blocks(question_count):
    columns = (108, 341) if question_count <= 30 else (87, 253, 419)
    rows = ceil(question_count / len(columns))
    row_gap = 19 if question_count == 90 else 29 if question_count <= 30 else 26
    option_gap = 31 if question_count <= 30 else 25
    return tuple(
        FieldBlock(
            f"Block {column + 1}",
            {
                "bubbleDimensions": (SAMPLE_SIZE, SAMPLE_SIZE),
                "bubbleValues": OPTIONS,
                "bubblesGap": option_gap * SCALE,
                "direction": "horizontal",
                "fieldLabels": [f"q{number}" for number in range(
                    column * rows + 1, min((column + 1) * rows, question_count) + 1,
                )],
                "fieldType": "QTYPE_MCQ4",
                "labelsGap": row_gap * SCALE,
                "origin": (left * SCALE - SAMPLE_SIZE // 2, 184 * SCALE - SAMPLE_SIZE // 2),
                "emptyValue": "",
            },
        )
        for column, left in enumerate(columns)
    )


def bubble_center(bubble):
    return ((bubble.x + SAMPLE_SIZE / 2) / SCALE, (bubble.y + SAMPLE_SIZE / 2) / SCALE)


def score(answers, key):
    return sum(
        weight for response, correct, weight in zip(answers, key, weights(len(key)))
        if response == correct
    )


def draw_code(page, matrix, x, y, size):
    unit = size / len(matrix)
    shape = page.new_shape()
    for row, col in np.argwhere(matrix == 0):
        shape.draw_rect(fitz.Rect(
            x + col * unit, y + row * unit, x + (col + 1) * unit, y + (row + 1) * unit
        ))
    shape.finish(width=0, color=None, fill=(0, 0, 0))
    shape.commit()


def write_label(page, font, label, x, y, size, limit=400):
    while font.text_length(label, fontsize=size) > limit and size > 8:
        size -= 1
    if font.text_length(label, fontsize=size) > limit:
        while font.text_length(label + "…", fontsize=size) > limit:
            label = label[:-1]
        label += "…"
    writer = fitz.TextWriter(page.rect)
    writer.append((x, y), label, font=font, fontsize=size)
    writer.write_text(page)


def make_blanks(exam, papers, marked=()):
    font = fitz.Font("helv")
    bold = fitz.Font("hebo")
    encoder = cv2.QRCodeEncoder_create()
    blocks = field_blocks(exam["question_count"])
    with fitz.open() as document:
        for paper in papers:
            page = document.new_page(width=PAGE_SIZE[0], height=PAGE_SIZE[1])
            for marker_id, (x, y) in enumerate(MARKERS):
                marker = cv2.aruco.generateImageMarker(MARKER_DICTIONARY, marker_id, 6)
                draw_code(page, marker, x, y, MARKER_SIZE)
            qr = encoder.encode(f"OMR1:{paper['code']}")
            x, y, right, _ = QR_RECT
            draw_code(page, qr, x, y, right - x)

            write_label(page, bold, "OMRChecker  /  JAVOB VARAQASI", 56, 43, 11)
            write_label(page, bold, exam["title"], 56, 78, 22, 380)
            write_label(page, font, f"O‘quvchi  ·  {paper['student_name']}", 56, 106, 14, 380)
            write_label(page, font, f"{exam['group_name']}  /  Variant {paper['variant']}  /  {exam['question_count']} savol", 56, 128, 12, 380)
            page.draw_line((56, 146), (539, 146), color=(0.6, 0.6, 0.6), width=0.6)
            for block in blocks:
                for bubble in block.traverse_bubbles[0]:
                    x, y = bubble_center(bubble)
                    page.insert_text((x - 3, y - 13), bubble.field_value, fontname="hebo", fontsize=9)
                for row in block.traverse_bubbles:
                    x, y = bubble_center(row[0])
                    page.insert_text((x - 31, y + 3), row[0].field_label[1:], fontsize=10)
                    for bubble in row:
                        page.draw_circle(bubble_center(bubble), 6.8, width=0.65)
                        number = int(bubble.field_label[1:])
                        if marked and bubble.field_value == marked[number - 1]:
                            page.draw_circle(bubble_center(bubble), 6, fill=(0.04, 0.04, 0.04))
            write_label(page, font, "Har savolda bitta doirani ruchka bilan to‘liq bo‘yang.", 56, 776, 10)
        return document.tobytes(deflate=True, garbage=3)


def iter_images(data):
    if data.startswith(b"%PDF-"):
        try:
            with fitz.open(stream=data, filetype="pdf") as document:
                if document.needs_pass or not 1 <= len(document) <= MAX_PAGES:
                    raise ScanError(f"PDF parolsiz va 1–{MAX_PAGES} sahifali bo‘lishi kerak.")
                for page in document:
                    size = max(page.rect.width, page.rect.height)
                    if size <= 0:
                        raise ScanError("PDF sahifasi o‘qilmadi.")
                    scale = min(2200 / size, 180 / 72)
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY)
                    yield np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
        except (fitz.FileDataError, RuntimeError, OverflowError) as error:
            raise ScanError("PDF faylini ochib bo‘lmadi.") from error
        return

    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG") or image.width * image.height > 45_000_000:
                raise ScanError("JPG yoki PNG surat yuklang. Chegara 45 megapiksel.")
            image.draft("L", (2200, 2200))
            image = ImageOps.exif_transpose(image)
            image.thumbnail((2200, 2200))
            yield np.asarray(image.convert("L"))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ScanError("JPG, PNG yoki PDF faylini o‘qib bo‘lmadi.") from error


def check_question_pdf(data):
    if len(data) > QUESTION_PDF_LIMIT or not data.startswith(b"%PDF-"):
        raise ValueError("Test savollari uchun 8 MB gacha PDF tanlang.")
    try:
        with fitz.open(stream=data, filetype="pdf") as document:
            if document.needs_pass or not 1 <= len(document) <= MAX_PAGES:
                raise ValueError(f"Savollar PDF’i parolsiz va 1–{MAX_PAGES} sahifali bo‘lsin.")
    except (fitz.FileDataError, RuntimeError) as error:
        raise ValueError("Savollar PDF’i o‘qilmadi.") from error


def align_page(image):
    detector = cv2.aruco.ArucoDetector(MARKER_DICTIONARY)
    corners, ids, _ = detector.detectMarkers(image)
    if ids is None or sorted(ids.ravel().tolist()) != list(range(len(MARKERS))):
        raise ScanError("Varaqning to‘rtta burchagi ko‘rinsin. Yaxshi yorug‘likda qayta suratga oling.")

    source = np.concatenate([corner.reshape(4, 2) for _, corner in sorted(zip(ids.ravel(), corners), key=lambda item: item[0])])
    target = np.float32([
        (x + dx, y + dy) for x, y in MARKERS
        for dx, dy in ((0, 0), (MARKER_SIZE, 0), (MARKER_SIZE, MARKER_SIZE), (0, MARKER_SIZE))
    ]) * SCALE
    transform, inliers = cv2.findHomography(source, target, cv2.RANSAC, 4.0)
    if transform is None or inliers.sum() < 12:
        raise ScanError("Varaqni tekislab, kamerani uning tepasidan tuting.")
    return cv2.warpPerspective(image, transform, SCAN_SIZE, borderValue=255)


def read_sheet_id(image):
    x0, y0, x1, y1 = (value * SCALE for value in QR_RECT)
    qr = image[y0 - 10:y1 + 10, x0 - 10:x1 + 10]
    detector = cv2.QRCodeDetector()
    enlarged = cv2.resize(qr, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    binary = cv2.threshold(enlarged, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    for candidate in (qr, enlarged, binary, cv2.copyMakeBorder(binary, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)):
        value, _, _ = detector.detectAndDecode(candidate)
        match = CODE_PATTERN.fullmatch(value)
        if match:
            return match[1]
    raise ScanError("QR-kod o‘qilmadi. Blankani yorug‘likda qayta suratga oling.")


def bubble_ink(image, bubble):
    x, y = bubble.x, bubble.y
    center = image[y:y + SAMPLE_SIZE, x:x + SAMPLE_SIZE]
    surroundings = image[y - 15:y + SAMPLE_SIZE + 15, x - 15:x + SAMPLE_SIZE + 15]
    white = np.percentile(surroundings, 85)
    return np.count_nonzero(center < white * 0.79) / center.size, white


def read_answers(image, code, question_count):
    blocks = field_blocks(question_count)
    layout = SimpleNamespace(page_dimensions=SCAN_SIZE, field_blocks=blocks)
    engine = ImageInstanceOps(CONFIG_DEFAULTS)
    detected, _, _, _ = engine.read_omr_response(layout, image, "QR blanka")
    answers = []
    for block in blocks:
        for row in block.traverse_bubbles:
            measurements = [bubble_ink(image, bubble) for bubble in row]
            possible = [letter for letter, (ink, _) in zip(OPTIONS, measurements) if ink >= 0.16]
            strong = [letter for letter, (ink, _) in zip(OPTIONS, measurements) if ink >= 0.48]
            recognized = detected[row[0].field_label]
            if min(white for _, white in measurements) < 110 or len(possible) > 1:
                answers.append("?")
            elif possible and (len(strong) != 1 or strong[0] != recognized):
                answers.append("?")
            else:
                answers.append(strong[0] if strong else "")
    preview = None
    if "?" in answers:
        success, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 86])
        if success:
            preview = encoded.tobytes()
    return Scan(code, tuple(answers), preview)
