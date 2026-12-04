# OMRChecker

Manage classes, create paper exams, scan QR-coded answer sheets, and share results.

## Run locally

Python 3.11 or later is required.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Set `OMR_ADMIN_EMAIL` and `OMR_ADMIN_PASSWORD` in `.env` and run `.venv/bin/python -m src.web`. The first startup stores the superadmin password as a hash. Use the account settings or email recovery to change it.

Sign in at [the local dashboard](http://127.0.0.1:8000). In **Boshqaruv → Foydalanuvchi qo‘shish**, create a teacher account and give the teacher their email and initial password. Teachers can change their password under **Sozlamalar**. Superadmin can open each account’s workspace, see its groups, exams, and scores, and export reports. Teachers manage their own exams.

SQLite data is stored in `.omr-data/` by default. Older shared groups and exams appear in the superadmin workspace. Live camera access requires localhost or HTTPS.

## Password recovery

Set `OMR_PUBLIC_URL` to the application's public HTTPS origin. To enable email recovery, set `OMR_SMTP_HOST` and `OMR_SMTP_FROM`, plus `OMR_SMTP_USER` and `OMR_SMTP_PASSWORD` if the relay requires authentication. The default transport is STARTTLS on port 587. Set `OMR_SMTP_SECURITY=ssl` for implicit TLS on port 465, or specify `OMR_SMTP_PORT` to override either default.

Reset links expire after 30 minutes and work once. A completed reset signs out existing sessions. Keep SMTP credentials in your local environment and omit reset URLs from production access logs. Use `OMR_SECURE_COOKIES=true` for HTTPS deployments.

## Tests

```sh
.venv/bin/python -m pip install -r requirements.dev.txt
.venv/bin/python -m pytest
```

For offline grading, run `python main.py -i <input-directory> -o outputs`.

[Technical specification](docs/TZ.md) · [MIT license](LICENSE)
