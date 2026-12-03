"""Load profile.yaml into a prompt-ready text block (no schema imposed: any keys work)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import yaml


def _render(value, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        out: list[str] = []
        for k, v in value.items():
            if isinstance(v, (dict, list)):
                out.append(f"{pad}{k}:")
                out.extend(_render(v, indent + 1))
            elif v not in (None, ""):
                out.append(f"{pad}{k}: {v}")
        return out
    if isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, (dict, list)):
                out.extend(_render(v, indent + 1))
            else:
                out.append(f"{pad}- {v}")
        return out
    return [f"{pad}{value}"]


def load_profile(path: Path) -> str | None:
    """Rendered profile text, or None if the file is missing/empty."""
    if not path.exists():
        return None
    data = yaml.safe_load(path.read_text())
    if not data:
        return None
    return "\n".join(_render(data))


def fingerprint(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:16]
