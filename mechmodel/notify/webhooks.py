"""Discord and Telegram alerting over stdlib HTTP (no extra dependencies)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from ..models import Signal
from .base import Notifier, format_signal


def _post_json(url: str, payload: dict, timeout: float = 10.0) -> str:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json", "User-Agent": "mechmodel/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace")


@dataclass
class DiscordNotifier(Notifier):
    """Post to a Discord webhook URL."""

    webhook_url: str
    timeout: float = 10.0
    name: str = "discord"

    def send(self, signal: Signal) -> None:
        colour = 0x2ECC71 if signal.direction == "long" else 0xE74C3C
        embed = {
            "title": f"{signal.instrument} {signal.direction.upper()} - {signal.model} model",
            "description": format_signal(signal, style="markdown"),
            "color": colour,
            "timestamp": signal.ts.isoformat(),
        }
        _post_json(self.webhook_url, {"embeds": [embed]}, self.timeout)


@dataclass
class TelegramNotifier(Notifier):
    """Send via the Telegram bot API."""

    token: str
    chat_id: str
    timeout: float = 10.0
    name: str = "telegram"

    def send(self, signal: Signal) -> None:
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        payload = {
            "chat_id": self.chat_id,
            "text": format_signal(signal, style="markdown").replace("**", "*"),
            "parse_mode": "Markdown",
        }
        _post_json(url, payload, self.timeout)
