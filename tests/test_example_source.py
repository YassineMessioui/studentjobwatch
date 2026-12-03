from pathlib import Path

from jobwatch.models import SourceQuery
from jobwatch.sources.example_fixture import ExampleFixtureSource
from jobwatch.sources.polite import PoliteFetcher
from jobwatch.store import Store

FIXTURE = Path(__file__).parent.parent / "examples" / "fixtures" / "offers.json"


def test_reads_hand_written_offers_without_touching_the_network():
    class Tripwire(PoliteFetcher):
        def _get(self, *a, **k):
            raise AssertionError("the example source must not use the network")

    offers = ExampleFixtureSource(FIXTURE).fetch(
        SourceQuery("demo"), Tripwire("x", "a@b.test"), set()
    )
    assert len(offers) == 12 and len({o.id for o in offers}) == 12
    assert all(o.source == "example_fixture" and o.lat and o.lon for o in offers)


def test_hours_hints_and_contacts_are_parsed_from_the_text():
    by_id = {o.id: o for o in ExampleFixtureSource(FIXTURE).fetch(SourceQuery("d"), None, set())}
    tutor = by_id["demo-001"]
    assert tutor.weekly_hours == 6 and "soir" in tutor.schedule_hints
    assert "jobs@brightpath.example.org" in tutor.contact and "01 23 45 67 89" in tutor.contact
    assert by_id["demo-003"].weekly_hours == 35
    assert "nuit" in by_id["demo-004"].schedule_hints
    assert {"week-end", "samedi", "dimanche"} <= set(by_id["demo-002"].schedule_hints)


def test_contract_filter_and_fresh_dates():
    only_cdi = ExampleFixtureSource(FIXTURE).fetch(
        SourceQuery("d", contract_types=["cdi"]), None, set()
    )
    assert [o.id for o in only_cdi] == ["demo-012"]
    assert all(
        o.published_at for o in ExampleFixtureSource(FIXTURE).fetch(SourceQuery("d"), None, set())
    )


def test_example_source_never_consumes_the_network_quota():
    store = Store(":memory:")
    for _ in range(10):
        ExampleFixtureSource(FIXTURE).fetch(SourceQuery("d"), None, set())
    assert store.count_fetch_runs("example_fixture", 24) == 0
