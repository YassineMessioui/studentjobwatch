"""Hand-written fake offers for previewing / test-sending the digest. No real data, no network."""

from __future__ import annotations

from datetime import date, timedelta

from jobwatch.config import AppConfig
from jobwatch.models import RawOffer
from jobwatch.scoring import score_offer
from jobwatch.store import Store

_TODAY = date.today()
SOURCE = "example_fixture"


def _o(
    i: int,
    title: str,
    company: str,
    town: str,
    contract: str,
    weekly: float | None,
    hints: list[str],
    salary: str,
    days: int | None,
    origin: str,
    minutes: float,
    est: bool = True,
    kw_desc: str = "",
) -> tuple[RawOffer, float, bool]:
    return (
        RawOffer(
            id=f"fx{i}",
            source=SOURCE,
            url=f"https://jobs.example.org/offers/fx{i}",
            title=title,
            company=company,
            contract_type=contract,
            location_label=town,
            weekly_hours=weekly,
            schedule_hints=hints,
            salary_label=salary,
            hours_label="",
            description=kw_desc,
            published_at=(_TODAY - timedelta(days=days)).isoformat() if days is not None else None,
            origin_url=origin,
        ),
        minutes,
        est,
    )


FIXTURES = [
    _o(
        1,
        "Teaching assistant (nursery school)",
        "Little Oaks School",
        "Exampleville (75)",
        "CDD",
        None,
        ["temps partiel"],
        "",
        0,
        "https://careers.example.org/jobs/fx1",
        34,
    ),
    _o(
        2,
        "Cello and viola teacher",
        "Exampleville Conservatory",
        "Exampleville (75)",
        "CDD",
        7,
        [],
        "",
        18,
        "",
        21,
        kw_desc="cello lessons",
    ),
    _o(
        3,
        "Nanny, 10.5 hours a week",
        "Happy Hands Childcare",
        "Exampleville (92)",
        "CDD",
        10.5,
        ["soir"],
        "12.4 EUR/h",
        2,
        "https://careers.example.org/jobs/fx3",
        32,
    ),
    _o(
        4,
        "Vending machine stocker",
        "Acme Vending",
        "Exampleville (93)",
        "CDD",
        8,
        ["week-end", "journée"],
        "Negotiable",
        13,
        "https://careers.example.org/jobs/fx4",
        31,
    ),
    _o(
        5,
        "Baby-sitter",
        "Sitter Co",
        "Exampleville (94)",
        "CDD",
        None,
        [],
        "12.3 EUR/h",
        11,
        "",
        44,
    ),
    _o(6, "Store assistant", "Initech Stores", "Exampleville (95)", "CDD", 35, [], "", 53, "", 44),
    _o(
        7,
        "After-school activity leader",
        "Exampleville Town Hall",
        "Exampleville (75)",
        "CDD",
        20,
        ["soir"],
        "12.3 EUR/h",
        1,
        "",
        34,
        est=False,
    ),
]


def fixture_scored(n: int, cfg: AppConfig) -> list:
    store = Store(":memory:")
    chosen = FIXTURES[:n]
    store.upsert_offers([o for o, _, _ in chosen])
    for o, minutes, est in chosen:
        store.put_commute(o.source, o.id, "transit", minutes, None, est)
    commutes = store.commutes_by_offer()
    rows = {r["id"]: r for r in store.all_offers()}
    return [score_offer(rows[o.id], commutes.get((o.source, o.id)), cfg) for o, _, _ in chosen]
