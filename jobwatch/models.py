from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class SourceQuery:
    """One search handed to a source adapter. `params` is adapter-specific (from config.yaml)."""

    name: str
    params: dict[str, Any] = field(default_factory=dict)
    contract_types: list[str] = field(default_factory=list)
    max_pages: int = 3  # the core clamps this to PoliteFetcher's hard maximum


@dataclass(slots=True)
class RawOffer:
    id: str
    source: str
    url: str
    title: str
    company: str
    contract_type: str
    location_label: str
    postcode: str | None = None
    lat: float | None = None
    lon: float | None = None
    hours_label: str = ""
    weekly_hours: float | None = None
    schedule_hints: list[str] = field(default_factory=list)
    salary_label: str = ""
    description: str = ""
    published_at: str | None = None
    origin_url: str = ""  # optional canonical link to the original listing
    contact: str = ""
