from pathlib import Path

import yaml

from jobwatch.config import Settings
from jobwatch.geo.router import HaversineRouter
from jobwatch.models import RawOffer, SourceQuery
from jobwatch.pipeline import run_once
from jobwatch.sources.base import SourceError
from jobwatch.sources.example_fixture import ExampleFixtureSource
from jobwatch.sources.polite import RobotsDisallowed
from jobwatch.store import Store

FIXTURE = Path(__file__).parent.parent / "examples" / "fixtures" / "offers.json"


class FakeSource:
    name = "example_fixture"

    def __init__(self, offers):
        self.offers = offers

    def fetch(self, q, fetcher, known_ids):
        return self.offers


class FakeGeo:
    def geocode(self, q, **kw):
        return (48.85, 2.35, "75000")

    def geocode_offer_location(self, label):
        return (48.86, 2.34, "75000")


class FakeNotifier:
    channel = "email"

    def __init__(self):
        self.sent, self.alerts = [], []

    def send(self, scored):
        self.sent.append(scored)

    def alert(self, subject, body):
        self.alerts.append(subject)


def _settings(tmp_path, **extra):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "home": {"address": "x", "lat": 48.85, "lon": 2.35},
                "searches": [{"name": "demo", "source": "example_fixture"}],
                "filters": {"max_weekly_hours": 35, "max_commute_minutes": 600},
                **extra,
            }
        )
    )
    return Settings(config_path=cfg, data_dir=tmp_path, _env_file=None)


def _args(n=None):
    return dict(geocoder=FakeGeo(), router=HaversineRouter(), notifier=n or FakeNotifier())


def test_dedupe_second_run_finds_nothing_new_and_sends_no_second_email(tmp_path):
    offers = ExampleFixtureSource(FIXTURE).fetch(SourceQuery("demo"), None, set())
    store, n = Store(":memory:"), FakeNotifier()
    s = _settings(tmp_path)
    r1 = run_once(s, store, FakeSource(offers), **_args(n))
    assert r1.new == len(offers) == 12 and len(n.sent) == 1
    r2 = run_once(s, store, FakeSource(offers), **_args(n))
    assert r2.new == 0 and len(n.sent) == 1  # no second email
    r3 = run_once(s, store, FakeSource([]), **_args(n))
    assert r3.error and n.alerts == ["0 offers parsed"]  # structure change alert


def test_runs_end_to_end_with_the_registry_and_no_network(tmp_path, monkeypatch):
    monkeypatch.chdir(Path(__file__).parent.parent)  # fixture path in config is relative
    store, n = Store(":memory:"), FakeNotifier()
    s = _settings(tmp_path)  # default source options: examples/fixtures/offers.json
    r = run_once(s, store, **_args(n))
    assert r.new == 12 and r.error is None and len(n.sent) == 1
    assert store.recent_runs()[0]["status"] == "ok"


def test_unknown_source_is_a_recorded_error_not_a_crash(tmp_path):
    s = _settings(tmp_path)
    cfg = yaml.safe_load(s.config_path.read_text())
    cfg["searches"] = [{"name": "x", "source": "does_not_exist"}]
    s.config_path.write_text(yaml.safe_dump(cfg))
    store = Store(":memory:")
    r = run_once(s, store, **_args())
    assert "unknown source" in r.error
    assert store.recent_runs()[0]["status"] == "error"


def test_politeness_stop_is_recorded_as_skipped_not_error(tmp_path):
    class Blocked(FakeSource):
        def fetch(self, q, fetcher, known_ids):
            raise RobotsDisallowed("robots.txt disallows https://site.example/listing")

    store = Store(":memory:")
    r = run_once(_settings(tmp_path), store, Blocked([]), **_args())
    assert r.error is None
    run = store.recent_runs()[0]
    assert run["status"] == "skipped" and "robots.txt" in run["error"]


def test_source_failure_is_recorded_and_other_work_continues(tmp_path):
    class Broken(FakeSource):
        def fetch(self, q, fetcher, known_ids):
            raise SourceError("page layout changed")

    store = Store(":memory:")
    r = run_once(_settings(tmp_path), store, Broken([]), **_args())
    assert r.error == "page layout changed"
    assert store.recent_runs()[0]["status"] == "error"


def test_expiry_after_three_missed_runs():
    store = Store(":memory:")
    o = RawOffer(
        id="1",
        source="example_fixture",
        url="u",
        title="t",
        company="c",
        contract_type="CDD",
        location_label="X (91)",
    )
    store.upsert_offers([o])
    for _ in range(3):
        store.mark_missed("example_fixture", {"other"})
    assert store.all_offers()[0]["expired"] == 1
