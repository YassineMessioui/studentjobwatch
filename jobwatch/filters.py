"""Filters are evaluated at read time so config edits re-evaluate stored offers."""

from __future__ import annotations

from jobwatch.config import Filters
from jobwatch.text import norm


def matches_keywords(row, f: Filters) -> bool:
    blob = norm(f"{row['title']} {row['description']}")
    if any(norm(k) in blob for k in f.exclude_keywords):
        return False
    return not f.include_keywords or any(norm(k) in blob for k in f.include_keywords)


def passes_pre(row, f: Filters, include_inactive: bool = False) -> bool:
    """Cheap checks used before spending API calls on commute computation."""
    if not include_inactive and (row["hidden"] or row["expired"]):
        return False
    if row["weekly_hours"] is not None and row["weekly_hours"] > f.max_weekly_hours:
        return False
    return matches_keywords(row, f)


def passes_post(s, f: Filters) -> bool:
    if s.commute_minutes is not None and s.commute_minutes > f.max_commute_minutes:
        return False
    return s.avail_score >= f.min_availability_score


def filter_reasons(s, f: Filters) -> list[str]:
    """Why an offer would be hidden by the current filters (empty = it passes)."""
    row, out = s.row, []
    blob = norm(f"{row['title']} {row['description']}")
    hit = [k for k in f.exclude_keywords if norm(k) in blob]
    if hit:
        out.append(f"excluded keyword: {', '.join(hit)}")
    if f.include_keywords and not any(norm(k) in blob for k in f.include_keywords):
        out.append("no include keyword")
    if row["weekly_hours"] is not None and row["weekly_hours"] > f.max_weekly_hours:
        out.append(f"{row['weekly_hours']:g} h/week > max {f.max_weekly_hours:g}")
    if s.commute_minutes is not None and s.commute_minutes > f.max_commute_minutes:
        out.append(f"commute {s.commute_minutes:.0f} min > max {f.max_commute_minutes:g}")
    if s.avail_score < f.min_availability_score:
        out.append(f"availability {s.avail_score:.2f} < min {f.min_availability_score:g}")
    dq = disqualified_reason(s)
    if dq:
        out.append(dq)
    return out


def disqualified_reason(s) -> str:
    """'disqualified by your profile: <requirement>' for AI-disqualified offers, else ''."""
    a = getattr(s, "analysis", None)
    if not a or a.get("verdict") != "disqualified":
        return ""
    req = next(
        (
            b["requirement"]
            for b in a.get("blockers", [])
            if b.get("verified") and b.get("kind") not in ("schedule", "other")
        ),
        "",
    )
    return f"disqualified by your profile: {req}" if req else "disqualified by your profile"
