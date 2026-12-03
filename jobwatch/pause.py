"""'I found a job': pause everything (scheduled runs, emails, scraping) with a flag file."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path


def _flag(data_dir: Path) -> Path:
    return data_dir / "paused"


def is_paused(data_dir: Path) -> bool:
    return _flag(data_dir).exists()


def paused_since(data_dir: Path) -> str | None:
    f = _flag(data_dir)
    return f.read_text().strip() if f.exists() else None


def pause(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    f = _flag(data_dir)
    if not f.exists():
        f.write_text(datetime.now(UTC).isoformat(timespec="seconds"))


def resume(data_dir: Path) -> None:
    _flag(data_dir).unlink(missing_ok=True)
