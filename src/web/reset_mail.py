import os
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from email.message import EmailMessage
from threading import BoundedSemaphore
from urllib.parse import urlsplit


@dataclass(frozen=True)
class SMTPSettings:
    public_url: str
    host: str
    port: int
    security: str
    sender: str
    username: str
    password: str = field(repr=False)

    @classmethod
    def from_environment(cls):
        host = os.getenv("OMR_SMTP_HOST", "").strip()
        if not host:
            return None
        public_url = os.getenv("OMR_PUBLIC_URL", "").strip().rstrip("/")
        parsed = urlsplit(public_url)
        if (
            not parsed.hostname
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or any(character.isspace() for character in public_url)
            or (
                parsed.scheme != "https"
                and not (
                    parsed.scheme == "http"
                    and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            )
        ):
            raise ValueError("OMR_PUBLIC_URL must be the application's HTTPS origin, or localhost for development.")

        sender = os.getenv("OMR_SMTP_FROM", "").strip()
        security = os.getenv("OMR_SMTP_SECURITY", "starttls").strip().lower()
        if not sender or security not in {"starttls", "ssl"}:
            raise ValueError("Set OMR_SMTP_FROM and use starttls or ssl for OMR_SMTP_SECURITY.")
        username = os.getenv("OMR_SMTP_USER", "").strip()
        password = os.getenv("OMR_SMTP_PASSWORD", "")
        if bool(username) != bool(password):
            raise ValueError("Set both OMR_SMTP_USER and OMR_SMTP_PASSWORD, or leave both empty.")
        port = int(os.getenv("OMR_SMTP_PORT") or (465 if security == "ssl" else 587))
        if not 1 <= port <= 65535:
            raise ValueError("OMR_SMTP_PORT must be between 1 and 65535.")
        return cls(public_url, host, port, security, sender, username, password)


class PasswordResetMailer:
    def __init__(self, settings, logger):
        self.settings = settings
        self.logger = logger
        self.pending = BoundedSemaphore(16)
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="omr-mail")

    def enqueue(self, recipient, reset_path):
        if not self.pending.acquire(blocking=False):
            self.logger.warning("Password reset email queue is full.")
            return False
        try:
            future = self.executor.submit(self.send, recipient, reset_path)
        except RuntimeError:
            self.pending.release()
            self.logger.warning("Password reset email worker is unavailable.")
            return False
        future.add_done_callback(lambda _: self.pending.release())
        return True

    def send(self, recipient, reset_path):
        config = self.settings
        try:
            message = EmailMessage()
            message["From"] = config.sender
            message["To"] = recipient
            message["Subject"] = "OMRChecker · Parolni tiklash"
            message.set_content(
                "OMRChecker hisobingiz uchun yangi parol o‘rnatish havolasi:\n\n"
                f"{config.public_url}{reset_path}\n\n"
                "Havola 30 daqiqa amal qiladi va bir marta ishlatiladi. "
                "Agar so‘rov yubormagan bo‘lsangiz, xatni e’tiborsiz qoldiring.\n"
            )

            tls = ssl.create_default_context()
            if config.security == "ssl":
                connection = smtplib.SMTP_SSL(config.host, config.port, timeout=8, context=tls)
            else:
                connection = smtplib.SMTP(config.host, config.port, timeout=8)
            with connection as smtp:
                if config.security == "starttls":
                    smtp.starttls(context=tls)
                if config.username:
                    smtp.login(config.username, config.password)
                smtp.send_message(message)
        except (OSError, ValueError) as error:
            self.logger.warning("Password reset email delivery failed (%s).", type(error).__name__)
