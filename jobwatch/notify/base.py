from __future__ import annotations

from typing import Protocol


class Notifier(Protocol):
    channel: str

    def send(self, scored_offers: list) -> None: ...
    def alert(self, subject: str, body: str) -> None: ...
