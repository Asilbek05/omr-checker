"""Kalitni o‘qish va ball hisoblash."""
import re
from dataclasses import dataclass

from .sheet import OPTIONS


DTM_WEIGHTS = (11,) * 30 + (31,) * 30 + (21,) * 30


@dataclass(frozen=True)
class Grade:
    correct: int
    wrong: int
    blank: int
    points: int
    max_points: int

    @property
    def percent(self):
        return round(100 * self.points / self.max_points) if self.max_points else 0


def weights(count, scoring):
    return DTM_WEIGHTS if scoring == "dtm" and count == 90 else (10,) * count


def max_points(count, scoring):
    return sum(weights(count, scoring))


def format_points(tenths):
    return f"{tenths / 10:.1f}".removesuffix(".0").replace(".", ",")


def parse_key(raw, count):
    """«ABCD…», «a b c d», «1A 2B …» yoki «1. A» qatorlari → uzunligi count bo‘lgan satr ('-' — kiritilmagan)."""
    text = (raw or "").upper().strip()
    if not text:
        return "-" * count
    if re.search(r"\d", text):
        pairs = re.findall(r"(\d{1,2})\s*[.):\-]?\s*([ABCD])", text)
        if not pairs:
            raise ValueError("Kalitni «ABCD…» yoki «1A 2B …» ko‘rinishida yozing.")
        key = ["-"] * count
        for number, letter in pairs:
            if not 1 <= int(number) <= count:
                raise ValueError(f"Kalitda {number}-savol bor, testda esa {count} ta savol.")
            key[int(number) - 1] = letter
        return "".join(key)
    letters = re.sub(r"[\s,;.|/]+", "", text).replace("?", "-").replace("_", "-")
    if not re.fullmatch(r"[ABCD-]*", letters):
        raise ValueError("Kalitda faqat A, B, C, D harflari bo‘lsin.")
    if len(letters.rstrip("-")) > count:
        raise ValueError(f"Kalitda {count} tadan ko‘p javob bor.")
    return letters[:count].ljust(count, "-")


def is_complete(key, count):
    return bool(key) and len(key) == count and all(letter in OPTIONS for letter in key)


def grade(answers, key, scoring):
    correct = wrong = blank = points = 0
    for answer, right, weight in zip(answers, key, weights(len(key), scoring)):
        if answer == right:
            correct += 1
            points += weight
        elif answer == "-":
            blank += 1
        else:
            wrong += 1
    return Grade(correct, wrong, blank, points, max_points(len(key), scoring))
