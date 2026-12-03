from __future__ import annotations

import smtplib
from email.message import EmailMessage

from jobwatch.config import AppConfig, Settings
from jobwatch.notify.digest import build_message


class EmailNotifier:
    channel = "email"

    def __init__(self, settings: Settings, to: str, cfg: AppConfig | None = None) -> None:
        self.s, self.to = settings, to
        self.cfg = cfg or AppConfig()

    def _deliver(self, msg: EmailMessage) -> None:
        s = self.s
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=30) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password)
            smtp.send_message(msg)

    def send(self, scored_offers: list) -> None:
        self._deliver(
            build_message(
                scored_offers, self.cfg, self.s, self.to, skipped=getattr(self, "skipped", 0)
            )
        )

    def alert(self, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = (
            f"JobWatch ALERT: {subject}",
            self.s.mail_from,
            self.to,
        )
        msg.set_content(body)
        self._deliver(msg)
