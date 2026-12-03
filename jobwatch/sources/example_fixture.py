"""Example source: reads hand-written fake offers from a JSON file. No network, no API keys.

It is what the demo, the tests and CI run on, and a minimal template for writing your own adapter
(see docs/writing-a-source.md). Every company, address and contact in the fixture is invented.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from jobwatch.models import RawOffer, SourceQuery
from jobwatch.sources.base import SourceError
from jobwatch.sources.polite import PoliteFetcher
from jobwatch.text import detect_hints, extract_contact, parse_weekly_hours

NAME = "example_fixture"
DEFAULT_PATH = "examples/fixtures/offers.json"


class ExampleFixtureSource:
    name = NAME

    def __init__(self, path: str | Path = DEFAULT_PATH) -> None:
        self.path = Path(path)

    def fetch(
        self, query: SourceQuery, fetcher: PoliteFetcher, known_ids: set[str]
    ) -> list[RawOffer]:
        # Local file only: the fetcher is deliberately unused, so the politeness quota is untouched.
        try:
            raw: list[dict[str, Any]] = json.loads(self.path.read_text())
        except (OSError, ValueError) as e:
            raise SourceError(f"cannot read fixture {self.path}: {e}") from e
        wanted = {c.upper() for c in query.contract_types}
        offers = []
        for o in raw:
            if wanted and str(o.get("contract_type", "")).upper() not in wanted:
                continue
            desc = o.get("description", "")
            hours = o.get("hours_label", "")
            posted = date.today() - timedelta(days=int(o.get("posted_days_ago", 0)))
            offers.append(
                RawOffer(
                    id=str(o["id"]),
                    source=NAME,
                    url=o.get("url", f"https://jobs.example.org/offers/{o['id']}"),
                    title=o["title"],
                    company=o.get("company", ""),
                    contract_type=o.get("contract_type", ""),
                    location_label=o.get("location_label", ""),
                    postcode=o.get("postcode"),
                    lat=o.get("lat"),
                    lon=o.get("lon"),
                    hours_label=hours,
                    weekly_hours=parse_weekly_hours(o["title"], hours, desc),
                    schedule_hints=detect_hints(o["title"], hours, desc),
                    salary_label=o.get("salary_label", ""),
                    description=desc,
                    published_at=posted.isoformat(),
                    contact=extract_contact(desc),
                )
            )
        return offers


def create(options: dict[str, Any]) -> ExampleFixtureSource:
    return ExampleFixtureSource(options.get("path", DEFAULT_PATH))
