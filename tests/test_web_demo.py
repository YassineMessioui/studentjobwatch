"""The web page rendering with the demo fixtures (the same data the README screenshot uses)."""

from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from jobwatch.config import Settings
from jobwatch.geo.router import HaversineRouter
from jobwatch.pipeline import run_once
from jobwatch.store import Store
from jobwatch.web.app import create_app

ROOT = Path(__file__).parent.parent


class NoGeo:
    def geocode(self, *a, **k):
        return None

    def geocode_offer_location(self, *a):
        return None


def _demo(tmp_path, monkeypatch):
    monkeypatch.chdir(ROOT)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "home": {"address": "1 Rue Exemple, 75000 Paris", "lat": 48.8566, "lon": 2.3522},
                "searches": [{"name": "demo", "source": "example_fixture"}],
                "filters": {
                    "max_weekly_hours": 20,
                    "max_commute_minutes": 60,
                    "exclude_keywords": ["night"],
                },
                "availability": {
                    "mon": ["18:00-22:00"],
                    "wed": ["18:00-22:00"],
                    "sat": ["09:00-20:00"],
                },
            }
        )
    )
    s = Settings(config_path=cfg, data_dir=tmp_path, _env_file=None)
    st = Store(":memory:")
    run_once(s, st, geocoder=NoGeo(), router=HaversineRouter())
    return TestClient(create_app(s, st)), st


def test_ranked_page_shows_offers_with_commute_hours_and_explanations(tmp_path, monkeypatch):
    c, _ = _demo(tmp_path, monkeypatch)
    page = c.get("/").text
    assert "Evening maths &amp; physics tutor" in page or "Evening maths & physics tutor" in page
    assert "6 h/week" in page and "Est." in page  # straight-line commute is labelled an estimate
    assert "Night security agent" not in page  # excluded keyword
    assert "Junior backend developer" not in page  # 35 h/week > max 20: hidden by the hours filter
    assert "hidden by your filters" in page


def test_show_all_reveals_filtered_offers_with_the_reason(tmp_path, monkeypatch):
    c, _ = _demo(tmp_path, monkeypatch)
    page = c.get("/", params={"show_all": "true"}).text
    assert "Night security agent" in page and "excluded keyword: night" in page
    assert "Junior backend developer" in page and "35 h/week &gt; max 20" in page


def test_all_four_sorts_work_and_best_match_leads(tmp_path, monkeypatch):
    c, _ = _demo(tmp_path, monkeypatch)
    for sort in ("combined", "commute", "availability", "newest"):
        r = c.get("/", params={"sort": sort})
        assert r.status_code == 200 and "Weekend barista" in r.text
    by_commute = c.get("/", params={"sort": "commute"}).text
    assert by_commute.index("Weekend barista") < by_commute.index("Library assistant")


def test_runs_page_lists_the_demo_run(tmp_path, monkeypatch):
    c, _ = _demo(tmp_path, monkeypatch)
    page = c.get("/run").text
    assert "example_fixture:demo" in page and ">ok<" in page


def test_share_of_yearly_cap_is_shown_only_when_configured(tmp_path, monkeypatch):
    c, st = _demo(tmp_path, monkeypatch)
    st.db.execute(
        "UPDATE offers SET hours_label='CDD - 6 Mois - 10H/semaine', weekly_hours=10 WHERE id='demo-005'"
    )
    st.db.commit()
    assert "% of cap" not in c.get("/").text  # no cap configured: no share displayed
    cfg = tmp_path / "config.yaml"
    data = yaml.safe_load(cfg.read_text())
    data["yearly_hours_cap"] = 1000
    cfg.write_text(yaml.safe_dump(data))
    page = c.get("/").text
    assert "% of cap" in page and "≈ 260 h total" in page
