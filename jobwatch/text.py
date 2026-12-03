"""Text helpers: accent-insensitive normalisation, hours and schedule-hint extraction."""

from __future__ import annotations

import re
import unicodedata
from datetime import date


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.casefold())
    return "".join(c for c in s if not unicodedata.combining(c))


_HOURS_RE = re.compile(
    r"(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:h|heures?)\b(?:\s*/?\s*(?:par\s+)?(sem\w*))?"
)
_HOURS_RE_STRICT = re.compile(
    r"(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:h|heures?)\s*(?:/|par\s+|hebdo)\s*(?:sem\w*|hebdo\w*)?"
)


def parse_weekly_hours(*texts: str) -> float | None:
    """Return weekly hours if explicitly stated ('20H/semaine', '35h hebdo'), else None."""
    for t in texts:
        t = norm(t)
        hm = re.search(r"(\d{1,2})\s*h\s*(\d{2})\s*(?:/|par\s+)\s*sem", t)  # '22H18/semaine'
        if hm:
            v = int(hm.group(1)) + int(hm.group(2)) / 60
            if 0 < v <= 48:
                return round(v, 2)
        en = re.search(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:h|hours?)\s*(?:/|per|a|each)\s*week", t)
        if en:  # '20h/week', '6 hours per week', '10 hours a week'
            v = float(en.group(1).replace(",", "."))
            if 0 < v <= 48:
                return v
        m = _HOURS_RE_STRICT.search(t) or re.search(
            r"(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:h|heures?)\s*(?:de travail\s*)?(?:/|par)\s*sem", t
        )
        if m:
            v = float(m.group(1).replace(",", "."))
            if 0 < v <= 48:
                return v
    return None


_HINTS: dict[str, tuple[str, ...]] = {
    "soir": ("soir", "apres les cours", "apres-midi et soir", "fin de journee", "evening"),
    "week-end": ("week-end", "weekend", "week end"),
    "samedi": ("samedi", "saturday"),
    "dimanche": ("dimanche", "sunday"),
    "temps partiel": ("temps partiel", "mi-temps", "a temps partiel", "part-time", "part time"),
    "matin": ("matin", "morning"),
    "journée": ("journee", "en journee", "daytime", "day shift"),
    "horaires flexibles": (
        "horaires flexibles",
        "horaires variables",
        "horaires amenag",
        "flexible",
    ),
    "nuit": ("nuit", "night"),
}


def detect_hints(*texts: str) -> list[str]:
    blob = norm(" ".join(texts))
    out = []
    for hint, needles in _HINTS.items():
        if any(re.search(r"\b" + re.escape(n), blob) for n in needles):
            out.append(hint)
    return out


_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+33\s?|0)[1-9](?:[\s.\-]?\d{2}){4}(?!\d)"  # French numbers
    r"|(?<![\d+])\+\d{1,3}[\s.\-]?\d(?:[\s.\-]?\d){7,11}(?!\d)"  # other international numbers
)
_EMAIL_RE = re.compile(r"[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}")


def extract_contact(text: str) -> str:
    """Phone numbers / emails written in free text ('' if none)."""
    found = dict.fromkeys(_PHONE_RE.findall(text) + _EMAIL_RE.findall(text))
    return " · ".join(found)


def hours_summary(weekly: float | None, label: str) -> str:
    """'18 h/week x 6 months ~ 468 h total' from parsed hours and the contract duration."""
    months = re.search(r"(\d{1,2})\s*mois", norm(label or ""))
    if weekly is None:
        return label or "hours unknown"
    out = f"{weekly:g} h/week"
    if months:
        m = int(months.group(1))
        out += f" × {m} months ≈ {round(weekly * m * 52 / 12):d} h total"
    return out


def total_hours(weekly: float | None, label: str) -> float | None:
    """Estimated hours over the contract (weekly x months x 52/12); None if either is unknown."""
    months = re.search(r"(\d{1,2})\s*mois", norm(label or ""))
    if weekly is None or not months:
        return None
    return round(weekly * int(months.group(1)) * 52 / 12)


def hours_cells(weekly: float | None) -> dict | None:
    """Fixed-slot digits for the comb boxes: tens ('' if <10), ones, decimal ('' if whole)."""
    if weekly is None:
        return None
    whole, _, frac = f"{round(weekly, 1):.1f}".partition(".")
    return {"tens": whole[:-1], "ones": whole[-1], "dec": "" if frac == "0" else frac}


def days_ago(date_str: str | None, today: date | None = None) -> str:
    """'today' / 'yesterday' / 'N days ago' from an ISO date or timestamp; '' if unknown."""
    if not date_str:
        return ""
    try:
        d = date.fromisoformat(date_str[:10])
    except ValueError:
        return ""
    n = ((today or date.today()) - d).days
    return "today" if n <= 0 else "yesterday" if n == 1 else f"{n} days ago"
