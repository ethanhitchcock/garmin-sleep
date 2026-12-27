"""Email alerts through Resend."""

import logging

import requests

from .config import Config

log = logging.getLogger(__name__)


class Mailer:
    def __init__(self, config: Config) -> None:
        self._config = config

    def send(self, subject: str, body: str) -> bool:
        """Send an email. A failure is logged, never raised: alerts must not stop the watcher."""
        c = self._config
        if not (c.resend_api_key and c.email_from and c.email_to):
            log.warning("Email is not set up, so this was not sent: %s", subject)
            return False
        try:
            response = requests.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {c.resend_api_key}"},
                json={
                    "from": c.email_from,
                    "to": [c.email_to],
                    "subject": subject,
                    "text": body,
                },
                timeout=15,
            )
        except requests.RequestException as e:
            log.error("Email failed: %s", type(e).__name__)
            return False
        if not response.ok:
            log.error("Resend refused the email (HTTP %s): %s", response.status_code, response.text)
            return False
        return True
