"""Javob varaqasi: PDF maketi va suratdan o‘qish."""
import io
import re
from functools import lru_cache
from math import ceil
from pathlib import Path

import cv2
import numpy as np
import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError


OPTIONS = "ABCD"
VARIANTS = "ABCD"
DIGITS = "0123456789"
MAX_QUESTIONS = 90
MAX_PAGES = 60

PAGE = (595, 842)
SCALE = 2
SCAN_SIZE = (PAGE[0] * SCALE, PAGE[1] * SCALE)
MARKER = 28
MARKERS = ((22, 22), (545, 22), (545, 792), (22, 792))
QR_BOX = (464, 54, 538, 128)
NAME_BOX = (56, 86, 446, 124)
NAME_LABEL = (0, 0, 70, 12)
RADIUS = 6.3
DIGIT_X = tuple(124 + 21 * index for index in range(10))
DIGIT_Y = (162, 180)
VARIANT_X = tuple(436 + 26 * index for index in range(4))
VARIANT_Y = 172
FIRST_ROW = 218

CODE_PATTERN = re.compile(r"OMR2:([0-9a-f]{12})\Z")
DICTIONARY = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
ASSETS = Path(__file__).with_name("assets")

INK = (0.13, 0.14, 0.13)
SOFT = (0.45, 0.47, 0.45)
FAINT = (0.78, 0.79, 0.77)


class ScanError(ValueError):
    pass


# ---------------------------------------------------------------- layout

@lru_cache(maxsize=None)
def question_positions(count):
    """Har savol uchun A–D doiralari markazlari (pt)."""
    columns = 2 if count <= 30 else 3
    rows = ceil(count / columns)
    gap = min(34, 534 / max(rows - 1, 1))
    step = 32 if columns == 2 else 25
    starts = (140, 374) if columns == 2 else (100, 266, 432)
    positions = []
    for index in range(count):
        column, row = divmod(index, rows)
        y = FIRST_ROW + row * gap
        positions.append(tuple((starts[column] + option * step, y) for option in range(4)))
    return tuple(positions), rows, gap


def digit_positions():
    return tuple(tuple((x, y) for x in DIGIT_X) for y in DIGIT_Y)


def variant_positions(count):
    return tuple((x, VARIANT_Y) for x in VARIANT_X[:count])


# ---------------------------------------------------------------- PDF

@lru_cache(maxsize=1)
def _fonts():
    return (pymupdf.Font(fontfile=str(ASSETS / "Manrope-Medium.ttf")),
            pymupdf.Font(fontfile=str(ASSETS / "Manrope-ExtraBold.ttf")))


def _clean(text):
    return text.replace("ʻ", "‘").replace("ʼ", "’").replace("`", "‘")


def _text(page, font, text, x, y, size, color=INK, limit=None, align="left"):
    text = _clean(text)
    if limit:
        while font.text_length(text, fontsize=size) > limit and size > 7:
            size -= 0.5
        if font.text_length(text, fontsize=size) > limit:
            while text and font.text_length(text + "…", fontsize=size) > limit:
                text = text[:-1]
            text += "…"
    width = font.text_length(text, fontsize=size)
    if align == "right":
        x -= width
    elif align == "center":
        x -= width / 2
    writer = pymupdf.TextWriter(page.rect, color=color)
    writer.append((x, y), text, font=font, fontsize=size)
    writer.write_text(page, color=color)


def _matrix(page, matrix, x, y, size):
    unit = size / len(matrix)
    shape = page.new_shape()
    for row, col in np.argwhere(matrix == 0):
        shape.draw_rect(pymupdf.Rect(x + col * unit, y + row * unit,
                                     x + (col + 1) * unit + 0.05, y + (row + 1) * unit + 0.05))
    shape.finish(width=0, color=None, fill=(0, 0, 0))
    shape.commit()


def _circles(page, centers, radius=RADIUS, width=0.75, color=INK, fill=None):
    shape = page.new_shape()
    for center in centers:
        shape.draw_circle(center, radius)
    shape.finish(width=width, color=color, fill=fill)
    shape.commit()


def sheet_pdf(title, meta, count, variants, token, marks=None):
    """Bitta A4 blanka. `marks` faqat sinov uchun: {"answers": str, "number": int, "variant": str}."""
    regular, bold = _fonts()
    positions, rows, gap = question_positions(count)
    with pymupdf.open() as document:
        page = document.new_page(width=PAGE[0], height=PAGE[1])

        for marker_id, (x, y) in enumerate(MARKERS):
            _matrix(page, cv2.aruco.generateImageMarker(DICTIONARY, marker_id, 6), x, y, MARKER)
        qr = cv2.QRCodeEncoder_create().encode(f"OMR2:{token}")
        dark_y, dark_x = np.where(qr == 0)
        qr = qr[dark_y.min():dark_y.max() + 1, dark_x.min():dark_x.max() + 1]
        _matrix(page, qr, QR_BOX[0], QR_BOX[1], QR_BOX[2] - QR_BOX[0])

        _text(page, bold, "JAVOB VARAQASI", 56, 41, 7, SOFT)
        _text(page, bold, title, 56, 62, 17, limit=390)
        _text(page, regular, meta, 56, 77, 9, SOFT, limit=390)

        x0, y0, x1, y1 = NAME_BOX
        page.draw_rect(pymupdf.Rect(x0, y0, x1, y1), color=SOFT, width=0.8, radius=0.12)
        _text(page, regular, "Ism, familiya", x0 + 7, y0 + 10, 6.5, SOFT)

        _text(page, bold, "Jurnal raqami", 56, 152, 7.5)
        _text(page, regular, "o‘nlar", 56, DIGIT_Y[0] + 2.5, 7, SOFT)
        _text(page, regular, "birlar", 56, DIGIT_Y[1] + 2.5, 7, SOFT)
        for digit, x in zip(DIGITS, DIGIT_X):
            _text(page, bold, digit, x, 152, 7, SOFT, align="center")
        _circles(page, [center for row in digit_positions() for center in row], width=0.7)

        if len(variants) > 1:
            _text(page, bold, "Variant", VARIANT_X[0] - 16, VARIANT_Y + 2.5, 7.5, align="right")
            for label, (x, y) in zip(variants, variant_positions(len(variants))):
                _text(page, bold, label, x, y - 10, 7, SOFT, align="center")
            _circles(page, variant_positions(len(variants)), width=0.7)

        page.draw_line((56, 196), (539, 196), color=FAINT, width=0.6)

        number_size = 9 if count <= 30 else 7.5
        letter_size = 7.5
        columns = ceil(count / rows)
        for column in range(columns):
            first = positions[column * rows]
            for option, (x, _) in zip(OPTIONS, first):
                _text(page, bold, option, x, FIRST_ROW - 11.5, letter_size, SOFT, align="center")
            left, right = first[0][0] - 30, first[-1][0] + 10
            for row in range(5, rows, 5):
                if column * rows + row < count:
                    y = FIRST_ROW + (row - 0.5) * gap
                    page.draw_line((left, y), (right, y), color=FAINT, width=0.5, dashes="[1 2] 0")
        for number, row in enumerate(positions, 1):
            x, y = row[0]
            _text(page, bold, str(number), x - 12, y + 2.8, number_size, align="right")
        _circles(page, [center for row in positions for center in row])

        _circles(page, [(64, 781)], radius=4.2, width=0.6, fill=INK)
        _text(page, regular, "Doirani ruchka bilan to‘liq bo‘yang. Har savolga bitta javob.", 74, 783.5, 7.5, SOFT)
        _text(page, regular, "OMRChecker", 539, 783.5, 7, FAINT, align="right")

        if marks:
            _draw_marks(page, count, variants, marks)
        return document.tobytes(deflate=True, garbage=3)


def _draw_marks(page, count, variants, marks):
    positions, _, _ = question_positions(count)
    filled = []
    for row, answer in zip(positions, marks.get("answers", "")):
        filled += [row[OPTIONS.index(letter)] for letter in answer if letter in OPTIONS]
    number = marks.get("number")
    if number is not None:
        tens, units = divmod(number, 10)
        filled += [digit_positions()[0][tens], digit_positions()[1][units]]
    if marks.get("variant") and len(variants) > 1:
        filled.append(variant_positions(len(variants))[variants.index(marks["variant"])])
    if filled:
        _circles(page, filled, radius=5.2, width=0, color=None, fill=(0.05, 0.05, 0.08))


# ---------------------------------------------------------------- input

def iter_pages(data):
    """JPG/PNG/WebP surat yoki PDF sahifalarini kulrang massiv sifatida beradi."""
    if data.startswith(b"%PDF-"):
        try:
            with pymupdf.open(stream=data, filetype="pdf") as document:
                if document.needs_pass or not 1 <= len(document) <= MAX_PAGES:
                    raise ScanError(f"PDF parolsiz va 1–{MAX_PAGES} sahifali bo‘lsin.")
                for page in document:
                    side = max(page.rect.width, page.rect.height)
                    if side <= 0:
                        raise ScanError("PDF sahifasi o‘qilmadi.")
                    zoom = min(2400 / side, 200 / 72)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
                    yield np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
        except (pymupdf.FileDataError, RuntimeError, OverflowError) as error:
            raise ScanError("PDF faylini ochib bo‘lmadi.") from error
        return
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ("JPEG", "PNG", "WEBP", "MPO") or image.width * image.height > 60_000_000:
                raise ScanError("JPG, PNG yoki PDF yuklang.")
            image.draft("L", (2400, 2400))
            image = ImageOps.exif_transpose(image)
            image.thumbnail((2400, 2400))
            gray = np.asarray(image.convert("L"))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ScanError("Faylni o‘qib bo‘lmadi. JPG, PNG yoki PDF yuklang.") from error
    yield gray


# ---------------------------------------------------------------- reading

def _marker_targets():
    return {
        marker_id: np.float32([(x, y), (x + MARKER, y), (x + MARKER, y + MARKER), (x, y + MARKER)]) * SCALE
        for marker_id, (x, y) in enumerate(MARKERS)
    }


def _detect_markers(image):
    parameters = cv2.aruco.DetectorParameters()
    parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    detector = cv2.aruco.ArucoDetector(DICTIONARY, parameters)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8))
    candidates = [(image, 1), (clahe.apply(image), 1), (cv2.GaussianBlur(image, (3, 3), 0), 1)]
    if max(image.shape) < 2000:
        zoom = 2000 / max(image.shape)
        larger = cv2.resize(image, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
        candidates += [(larger, zoom), (clahe.apply(larger), zoom)]
    best = {}
    for candidate, zoom in candidates:
        corners, ids, _ = detector.detectMarkers(candidate)
        found = {}
        if ids is not None:
            for marker_id, corner in zip(ids.ravel().tolist(), corners):
                if marker_id < len(MARKERS) and marker_id not in found:
                    found[marker_id] = corner.reshape(4, 2) / zoom
        if len(found) > len(best):
            best = found
        if len(best) == len(MARKERS):
            break
    return best


def align(image):
    found = _detect_markers(image)
    if len(found) < 3:
        raise ScanError("Varaqning burchakdagi kvadratlari ko‘rinmadi. Varaqni to‘liq kadrga oling.")
    targets = _marker_targets()
    source = np.concatenate([found[key] for key in sorted(found)])
    target = np.concatenate([targets[key] for key in sorted(found)])
    transform, inliers = cv2.findHomography(source, target, cv2.RANSAC, 6.0)
    if transform is None or inliers.sum() < len(source) * 0.75:
        raise ScanError("Varaq qiyshiq tushdi. Telefonni varaq tepasida tekis tuting.")
    return cv2.warpPerspective(image, transform, SCAN_SIZE, flags=cv2.INTER_LINEAR, borderValue=255)


def read_code(aligned):
    x0, y0, x1, y1 = (int(value * SCALE) for value in QR_BOX)
    margin = 24
    crop = aligned[max(0, y0 - margin):y1 + margin, max(0, x0 - margin):x1 + margin]
    detector = cv2.QRCodeDetector()
    enlarged = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    binary = cv2.threshold(enlarged, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    padded = cv2.copyMakeBorder(binary, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=255)
    corner = aligned[:int(PAGE[1] * SCALE * 0.25), int(PAGE[0] * SCALE * 0.55):]
    for candidate in (crop, enlarged, binary, padded, corner):
        for reader in (detector, cv2.QRCodeDetectorAruco()):
            try:
                value, _, _ = reader.detectAndDecode(candidate)
            except cv2.error:
                continue
            match = CODE_PATTERN.fullmatch(value or "")
            if match:
                return match[1]
    return None


def _normalize(aligned):
    """Qog‘oz foni ~1.0, siyoh ~0 bo‘ladigan float xarita."""
    small = cv2.resize(aligned, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (13, 13))
    background = cv2.morphologyEx(small, cv2.MORPH_CLOSE, kernel)
    background = cv2.GaussianBlur(background, (0, 0), 2)
    background = cv2.resize(background, SCAN_SIZE, interpolation=cv2.INTER_LINEAR)
    return np.clip(aligned.astype(np.float32) / np.maximum(background.astype(np.float32), 24), 0, 1)


@lru_cache(maxsize=1)
def _disk(radius=8):
    size = radius * 2 + 1
    kernel = np.zeros((size, size), np.float32)
    cv2.circle(kernel, (radius, radius), radius, 1, -1)
    return kernel / kernel.sum()


@lru_cache(maxsize=1)
def _ring():
    radius = RADIUS * SCALE
    half = int(radius + 3)
    yy, xx = np.mgrid[-half:half + 1, -half:half + 1]
    distance = np.hypot(xx, yy)
    kernel = ((distance >= radius - 1.8) & (distance <= radius + 1.8)).astype(np.float32)
    return kernel / kernel.sum()


SEARCH = 11


def _decide(values, labels):
    order = np.argsort(values)[::-1]
    top, second = float(values[order[0]]), float(values[order[1]])
    if top < 0.16:
        return "-"
    if second >= 0.45:
        return "*" if second >= 0.62 else "?"
    if top >= 0.42 and top - second >= 0.28:
        return labels[order[0]]
    return "?"


def _smooth(offsets):
    """Qo‘shni qatorlar siljishini median bilan tekislaydi."""
    if len(offsets) < 3:
        return offsets
    values = np.array(offsets, np.float32)
    result = []
    for index in range(len(values)):
        window = values[max(0, index - 2):index + 3]
        result.append(tuple(int(round(value)) for value in np.median(window, axis=0)))
    return result


class ScannedPage:
    def __init__(self, image):
        self.aligned = align(image)
        self.token = read_code(self.aligned)
        self.paper = _normalize(self.aligned)
        darkness = np.clip((0.86 - self.paper) / 0.46, 0, 1)
        self._level = cv2.filter2D(darkness, -1, _disk(), borderType=cv2.BORDER_REPLICATE)
        self._rings = cv2.filter2D(darkness, -1, _ring(), borderType=cv2.BORDER_REPLICATE)

    @staticmethod
    def _pixels(center):
        return tuple(int(round(value * SCALE)) for value in center)

    def _offset(self, centers):
        """Bosilgan doira chiziqlari bo‘yicha qatorning haqiqiy joyini topadi (varaq egilsa ham)."""
        total = np.zeros((2 * SEARCH + 1, 2 * SEARCH + 1), np.float32)
        for center in centers:
            x, y = self._pixels(center)
            window = self._rings[y - SEARCH:y + SEARCH + 1, x - SEARCH:x + SEARCH + 1]
            if window.shape != total.shape:
                return (0, 0)
            total += window
        dy, dx = np.unravel_index(int(np.argmax(total)), total.shape)
        return (int(dx) - SEARCH, int(dy) - SEARCH)

    def _fill(self, center, offset):
        x, y = self._pixels(center)
        x, y = x + offset[0], y + offset[1]
        window = self._level[y - 2:y + 3, x - 2:x + 3]
        return float(window.max()) if window.size else 0.0

    def _read(self, rows, labels):
        offsets = _smooth([self._offset(row) for row in rows])
        return [_decide(np.array([self._fill(center, offset) for center in row]), labels)
                for row, offset in zip(rows, offsets)]

    def answers(self, count):
        positions, rows, _ = question_positions(count)
        result = []
        for start in range(0, count, rows):
            result += self._read(positions[start:start + rows], OPTIONS)
        return "".join(result)

    def variant(self, labels):
        if len(labels) < 2:
            return labels[0]
        choice = self._read([variant_positions(len(labels))], labels)[0]
        return choice if choice in labels else None

    def number(self):
        tens, units = self._read(digit_positions(), DIGITS)
        if units not in DIGITS or tens not in DIGITS + "-":
            return None
        value = (0 if tens == "-" else int(tens)) * 10 + int(units)
        return value or None

    def _crop(self, box, pad=3):
        x0, y0, x1, y1 = box
        return self.paper[int((y0 + pad) * SCALE):int((y1 - pad) * SCALE),
                          int((x0 + pad) * SCALE):int((x1 - pad) * SCALE)]

    def name_jpeg(self):
        """Qo‘lda yozilgan ism: fon oqartiriladi, rasm yozuv atrofidan qirqiladi. Ism yo‘q bo‘lsa None."""
        crop = self._crop(NAME_BOX).copy()
        label_x, label_y = (int((value - 3) * SCALE) for value in NAME_LABEL[2:])
        crop[:label_y, :label_x] = 1.0
        clean = np.clip((crop - 0.35) / 0.45, 0, 1)
        ink = cv2.morphologyEx((clean < 0.5).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        if int(ink.sum()) < 60:
            return None
        ys, xs = np.nonzero(ink)
        pad = 10
        y0, y1 = max(0, ys.min() - pad), min(ink.shape[0], ys.max() + pad + 1)
        x0, x1 = max(0, xs.min() - pad), min(ink.shape[1], xs.max() + pad + 1)
        trimmed = (clean[y0:y1, x0:x1] * 255).astype(np.uint8)
        return cv2.imencode(".jpg", trimmed, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()

    def sheet_jpeg(self):
        image = (self.paper * 255).astype(np.uint8)
        return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 70])[1].tobytes()


def name_signature(jpeg):
    """Ism izining kichik ikkilik xaritasi (bir varaqni qayta skanerlashni aniqlash uchun). Ism yo‘q bo‘lsa None."""
    if not jpeg:
        return None
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    small = cv2.resize((image < 128).astype(np.float32), (96, 24), interpolation=cv2.INTER_AREA)
    return cv2.dilate((small > 0.12).astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)


def same_handwriting(first, second):
    if first is None or second is None:
        return first is None and second is None
    union = np.logical_or(first, second).sum()
    return bool(union) and np.logical_and(first, second).sum() / union >= 0.45


# ---------------------------------------------------------------- overlay

def overlay(sheet_jpeg, count, answers, key, variant_labels="", variant=None):
    image = cv2.imdecode(np.frombuffer(sheet_jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return sheet_jpeg
    positions, _, gap = question_positions(count)
    green, red, amber, blue, neutral = (60, 150, 22), (52, 52, 214), (0, 150, 230), (200, 120, 20), (70, 70, 70)
    radius = int(RADIUS * SCALE) + 3

    def ring(center, color, thickness=3):
        x, y = (int(round(value * SCALE)) for value in center)
        cv2.circle(image, (x, y), radius, color, thickness, cv2.LINE_AA)

    for index, row in enumerate(positions):
        answer = answers[index] if index < len(answers) else "-"
        correct = key[index] if key and index < len(key) and key[index] in OPTIONS else None
        if answer in ("?", "*"):
            (x0, y0), (x1, _) = row[0], row[-1]
            cv2.rectangle(image, (int((x0 - 11) * SCALE), int((y0 - gap / 2 + 2) * SCALE)),
                          (int((x1 + 11) * SCALE), int((y0 + gap / 2 - 2) * SCALE)), amber, 3)
            continue
        if answer in OPTIONS:
            ring(row[OPTIONS.index(answer)], neutral if correct is None else green if answer == correct else red)
        if correct and answer != correct:
            ring(row[OPTIONS.index(correct)], blue, 2)
    if variant and len(variant_labels) > 1 and variant in variant_labels:
        ring(variant_positions(len(variant_labels))[variant_labels.index(variant)], blue, 2)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()
