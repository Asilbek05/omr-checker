import argparse
import os
from pathlib import Path

from dotenv import load_dotenv


def main():
    load_dotenv(dotenv_path=Path(".env"))
    parser = argparse.ArgumentParser(description="OMRChecker veb-panelini ishga tushirish")
    parser.add_argument("--host", default=os.getenv("OMR_HOST", "127.0.0.1"))
    parser.add_argument("--port", default=os.getenv("OMR_PORT", "8000"), type=int)
    parser.add_argument("--data", type=Path, default=os.getenv("OMR_DATA_DIR", ".omr-data"))
    parser.add_argument(
        "--secure-cookies",
        action=argparse.BooleanOptionalAction,
        default=os.getenv("OMR_SECURE_COOKIES", "").strip().lower() in {"1", "true", "yes", "on"},
    )
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("Port 1–65535 oralig‘ida bo‘lsin.")
    os.environ.setdefault("MPLBACKEND", "Agg")
    from .app import create_app

    try:
        app = create_app(args.data, os.environ.get("OMR_ADMIN_PASSWORD"), os.environ.get("OMR_SECRET_KEY"),
                         secure_cookies=args.secure_cookies, admin_email=os.environ.get("OMR_ADMIN_EMAIL"))
    except ValueError as error:
        parser.error(str(error))
    if not app.config["OMR_ADMIN_READY"]:
        app.logger.warning("Superadmin hisobini ochish uchun .env faylida OMR_ADMIN_EMAIL va OMR_ADMIN_PASSWORD ni kiriting.")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
