"""Availability fit + commute score + combined ranking. Explainable by design."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from jobwatch.config import AppConfig
from jobwatch.text import norm

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FULL_TIME_H = 35.0


def _parse_slot(s: str) -> tuple[float, float]:
    a, b = s.split("-")
    h = lambda x: int(x.split(":")[0]) + int(x.split(":")[1]) / 60  # noqa: E731
    return h(a), h(b)


def _slots(avail: dict[str, list[str]]) -> dict[str, list[tuple[float, float]]]:
    return {d: [_parse_slot(s) for s in avail.get(d, [])] for d in DAYS}


def _days_where(slots, pred, days=DAYS) -> list[str]:
    return [d for d in days if any(pred(a, b) for a, b in slots[d])]


def hours_fit(weekly: float | None, hours_label: str, max_hours: float) -> tuple[float, str]:
    if weekly is None and "temps plein" in hours_label.lower():
        weekly = FULL_TIME_H
    if weekly is None:
        return 0.5, "hours unknown"
    if weekly <= max_hours:
        score = 1.0
    else:
        score = max(0.0, 1 - (weekly - max_hours) / (FULL_TIME_H - max_hours))
    return score, f"{weekly:g} h/week"


def slot_fit(hints: list[str], avail: dict[str, list[str]]) -> tuple[float, str]:
    if not hints:
        return 0.6, "no schedule info"
    s = _slots(avail)
    wk = DAYS[:5]
    checks = {
        "soir": (_days_where(s, lambda a, b: b >= 20 or a >= 17), "evenings"),
        "week-end": (_days_where(s, lambda a, b: True, ["sat", "sun"]), "weekends"),
        "samedi": (_days_where(s, lambda a, b: True, ["sat"]), "Saturday"),
        "dimanche": (_days_where(s, lambda a, b: True, ["sun"]), "Sunday"),
        "matin": (_days_where(s, lambda a, b: a < 12), "mornings"),
        "journée": (_days_where(s, lambda a, b: a <= 9 and b >= 17, wk), "weekday daytime"),
    }
    matched, conflict, neutral = [], [], []
    for h in hints:
        if h in checks:
            days, label = checks[h]
            if days:
                matched.append(f"{label} ({_fmt_days(days)})")
            else:
                conflict.append(label)
        elif h == "nuit":
            conflict.append("nights")
        else:  # temps partiel, horaires flexibles
            neutral.append(h)
    if matched and not conflict:
        return 1.0, "matches " + ", ".join(matched)
    if matched:
        return 0.6, f"partly matches {', '.join(matched)}; conflicts {', '.join(conflict)}"
    if conflict:
        return 0.2, "conflicts: " + ", ".join(conflict)
    return 0.8, ", ".join(neutral)


def _fmt_days(days: list[str]) -> str:
    return ",".join(d.capitalize() for d in days)


def availability(row, cfg: AppConfig) -> tuple[float, str]:
    hints = json.loads(row["schedule_hints"] or "[]")
    hf, hr = hours_fit(row["weekly_hours"], row["hours_label"] or "", cfg.filters.max_weekly_hours)
    sf, sr = slot_fit(hints, cfg.availability)
    return round(hf * sf, 3), f"{hr}; {sr}"


def commute_score(minutes: float | None, max_minutes: float) -> float:
    if minutes is None:
        return 0.0
    return max(0.0, min(1.0, 1 - minutes / max_minutes))


@dataclass(slots=True)
class Scored:
    row: sqlite3.Row
    commute_minutes: float | None
    commute_estimate: bool
    transfers: int | None
    avail_score: float
    reason: str
    commute_score: float
    combined: float
    matched_keywords: list[str] = field(default_factory=list)
    analysis: dict | None = None  # AI read of the offer (see jobwatch/llm), if any


def score_offer(row, commute, cfg: AppConfig, analysis: dict | None = None) -> Scored:
    a, reason = availability(row, cfg)
    mins = commute["minutes"] if commute else None
    cs = commute_score(mins, cfg.filters.max_commute_minutes)
    w = cfg.weights
    blob = norm(f"{row['title']} {row['description']}")
    matched = [k for k in cfg.filters.preferred_keywords if norm(k) in blob]
    bonus = cfg.filters.keyword_bonus if matched else 0.0
    if matched:
        reason += f"; keyword bonus: {', '.join(matched)}"
    combined = min(1.0, w.availability * a + w.commute * cs + bonus)
    return Scored(
        row,
        mins,
        bool(commute["estimate"]) if commute else False,
        commute["transfers"] if commute else None,
        a,
        reason,
        cs,
        round(combined, 3),
        matched,
        analysis,
    )


SORTS = {
    "combined": lambda s: -s.combined,
    "commute": lambda s: s.commute_minutes if s.commute_minutes is not None else 1e9,
    "availability": lambda s: -s.avail_score,
    "newest": lambda s: s.row["first_seen_at"] or "",
}


def sort_scored(items: list[Scored], key: str) -> list[Scored]:
    items = list(items)
    if key == "newest":
        out = sorted(items, key=SORTS[key], reverse=True)
    else:
        out = sorted(items, key=SORTS.get(key, SORTS["combined"]))
    # offers the AI judged disqualified always go last (stable: order within groups is kept)
    return [s for s in out if not is_disqualified(s)] + [s for s in out if is_disqualified(s)]


def is_disqualified(s: Scored) -> bool:
    return bool(s.analysis and s.analysis.get("verdict") == "disqualified")
