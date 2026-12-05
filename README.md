# OMRChecker

Teachers print one answer sheet per test, students fill it in, and a phone photo grades it. No class list is needed up front.

## How it works

1. **Create a test.** Set the number of questions (1–90) and up to four variants. You can type the answer key, tap it in, or photograph a sheet you filled in with the correct answers. The key can also be added after scanning.
2. **Print the sheet.** Every student gets the same page, so you can photocopy it. Students write their name, bubble their class-register number and, when there are several variants, their variant.
3. **Scan.** Use the camera (one tap per sheet) or upload photos and PDFs. Each sheet is graded as soon as it is uploaded. The QR code routes every sheet to its own test, so you can scan sheets from different tests in one batch.
4. **Review.** Unclear marks are flagged. The review page shows the scanned sheet with correct, wrong and unclear answers marked. When you type a student's name once, the same register number in that class gets the name automatically in later tests.
5. **Export.** Download results as an Excel file, and see the share of correct answers for each question.

A 90-question test can use DTM scoring (1.1, 3.1 and 2.1 points per block, 189 in total).

## Run locally

Python 3.11 or later is required.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Set `OMR_ADMIN_EMAIL` and `OMR_ADMIN_PASSWORD` in `.env`, then run `.venv/bin/python -m src.web` and open <http://127.0.0.1:8000>. The admin adds teacher accounts under **Sozlamalar**. Each teacher sees only their own tests.

The live camera requires localhost or HTTPS. On plain HTTP, phones fall back to the system camera. SQLite data is stored in `.omr-data/`.

## Password recovery

Set `OMR_PUBLIC_URL` to the public HTTPS origin, plus `OMR_SMTP_HOST` and `OMR_SMTP_FROM` (and `OMR_SMTP_USER` / `OMR_SMTP_PASSWORD` if the relay requires them). The default transport is STARTTLS on port 587. Use `OMR_SMTP_SECURITY=ssl` for port 465, or set `OMR_SMTP_PORT`. Reset links expire after 30 minutes and work once. Use `OMR_SECURE_COOKIES=true` behind HTTPS.

## Tests

```sh
.venv/bin/python -m pip install -r requirements.dev.txt
.venv/bin/python -m pytest
```

[Technical specification (Uzbek)](docs/TZ.md) · [MIT license](LICENSE) · Manrope font: SIL Open Font License
