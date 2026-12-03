import pytest
from fastapi.testclient import TestClient

from jobwatch.config import Settings
from jobwatch.models import RawOffer
from jobwatch.store import Store
from jobwatch.web.app import create_app


def test_web(tmp_path):
    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="http://x",
                title="Cours du soir",
                company="Acme",
                contract_type="CDD",
                location_label="X (91)",
                schedule_hints=["soir"],
            )
        ]
    )
    c = TestClient(create_app(s, st))
    for sort in ("combined", "commute", "availability", "newest"):
        r = c.get("/", params={"sort": sort, "show_all": "true"})
        assert r.status_code == 200 and "Cours du soir" in r.text
    assert c.get("/runs").status_code == 200
    c.post("/hide", data={"source": "example_fixture", "offer_id": "1"})
    assert "Cours du soir" not in c.get("/", params={"show_all": "true"}).text


def test_show_all_shows_filtered(tmp_path):
    (tmp_path / "c.yaml").write_text(
        "searches: []\nfilters: {include_keywords: [python], max_weekly_hours: 20}\n"
    )
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="2",
                source="example_fixture",
                url="http://y",
                title="Caissier",
                company="Shop",
                contract_type="CDD",
                location_label="X (91)",
                weekly_hours=35,
            )
        ]
    )
    c = TestClient(create_app(s, st))
    t = c.get("/").text
    assert "Caissier" not in t and "1 hidden by your filters" in t
    t = c.get("/", params={"show_all": "true"}).text
    assert "Caissier" in t and "no include keyword" in t and "35 h/week &gt; max 20" in t


def _client(tmp_path):
    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="9",
                source="example_fixture",
                url="http://z",
                title="Cours",
                company="C",
                contract_type="CDD",
                location_label="X (91)",
                schedule_hints=["soir"],
            )
        ]
    )
    return TestClient(create_app(s, st)), st


def test_hide_and_unhide_without_redirect(tmp_path):
    c, st = _client(tmp_path)
    h = {"X-Requested-With": "fetch"}
    r = c.post(
        "/hide",
        data={"source": "example_fixture", "offer_id": "9"},
        headers=h,
        follow_redirects=False,
    )
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert st.all_offers()[0]["hidden"] == 1
    r = c.post("/unhide", data={"source": "example_fixture", "offer_id": "9"}, headers=h)
    assert r.json() == {"ok": True} and st.all_offers()[0]["hidden"] == 0
    # plain form still redirects
    r = c.post("/hide", data={"source": "example_fixture", "offer_id": "9"}, follow_redirects=False)
    assert r.status_code == 303


def test_run_now_is_visible_immediately_and_finishes(tmp_path):
    import time

    c, st = _client(tmp_path)
    assert c.get("/status").json()["running"] is False
    r = c.post("/run", headers={"X-Requested-With": "fetch"})
    assert r.json()["started"] is True
    for _ in range(100):
        if not c.get("/status").json()["running"]:
            break
        time.sleep(0.05)
    assert c.get("/status").json()["running"] is False
    frag = c.get("/runs/table")
    assert frag.status_code == 200 and "<html" not in frag.text
    assert c.get("/runs").status_code == 200


def test_status_version_changes_when_data_changes(tmp_path):
    c, st = _client(tmp_path)
    v1 = c.get("/status").json()["version"]
    st.set_hidden("example_fixture", "9", True)  # hiding must NOT change the version
    assert c.get("/status").json()["version"] == v1
    rid = st.start_run("x")
    st.finish_run(rid, "ok")
    assert c.get("/status").json()["version"] != v1


def test_basic_auth_ascii_password(tmp_path):
    (tmp_path / "c.yaml").write_text("searches: []\n")
    s = Settings(config_path=tmp_path / "c.yaml", web_password="s3cret-Pass", _env_file=None)
    c = TestClient(create_app(s, Store(":memory:")))
    assert c.get("/status").status_code == 401
    assert c.get("/status", auth=("jobwatch", "wrong")).status_code == 401
    assert c.get("/status", auth=("jobwatch", "s3cret-Pass")).status_code == 200
    assert c.get("/status", auth=("jobwatch", "pässwörd")).status_code == 401  # no 500


def test_serve_rejects_non_ascii_password(tmp_path, monkeypatch):
    from jobwatch.cli import main

    monkeypatch.setenv("WEB_PASSWORD", "pässwörd")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    with pytest.raises(SystemExit) as e:
        main(["serve"])
    assert "ASCII" in str(e.value)


def test_pause_banner_and_run_now_blocked(tmp_path):
    (tmp_path / "c.yaml").write_text("searches: []\n")
    s = Settings(config_path=tmp_path / "c.yaml", data_dir=tmp_path, _env_file=None)
    c = TestClient(create_app(s, Store(":memory:")))
    assert 'class="paused"' not in c.get("/runs").text
    assert "I found a job" in c.get("/runs").text
    assert c.post("/pause", follow_redirects=False).status_code == 303
    page = c.get("/runs").text
    assert 'class="paused"' in page and "Resume JobWatch" in page
    r = c.post("/run", headers={"X-Requested-With": "fetch"}).json()
    assert r["started"] is False and r["paused"] is True
    c.post("/resume")
    assert 'class="paused"' not in c.get("/runs").text


def _client_with_offers(tmp_path):
    (tmp_path / "c.yaml").write_text("searches: []\nfilters: {max_weekly_hours: 35}\n")
    s = Settings(config_path=tmp_path / "c.yaml", _env_file=None)
    st = Store(":memory:")
    st.upsert_offers(
        [
            RawOffer(
                id="1",
                source="example_fixture",
                url="u",
                title="Maths tutor",
                company="A",
                contract_type="CDD",
                location_label="X (75)",
                weekly_hours=5,
            ),
            RawOffer(
                id="2",
                source="example_fixture",
                url="u",
                title="Barista",
                company="B",
                contract_type="CDD",
                location_label="X (75)",
                weekly_hours=8,
            ),
        ]
    )
    return TestClient(create_app(s, st))


def test_filters_are_remembered_between_visits(tmp_path):
    c = _client_with_offers(tmp_path)
    first = c.get("/")
    assert "filters saved on this browser" not in first.text and "Maths tutor" in first.text
    c.get("/", params={"sort": "commute", "q": "tutor", "max_commute": "45", "show_all": "true"})
    page = c.get("/").text  # a bare visit: no query string at all
    assert "Barista" not in page and "Maths tutor" in page  # keyword 'tutor' was restored
    assert 'value="commute" selected' in page and 'value="tutor"' in page
    assert 'name="show_all" value="true" checked' in page and 'value="45"' in page
    assert "filters saved on this browser" in page


def test_explicit_params_beat_saved_ones_and_replace_them(tmp_path):
    c = _client_with_offers(tmp_path)
    c.get("/", params={"q": "tutor"})
    assert "Barista" in c.get("/", params={"q": "barista"}).text  # new search wins
    after = c.get("/").text  # ...and becomes the remembered one
    assert "Maths tutor" not in after and "Barista" in after


def test_unchecked_toggles_are_saved_as_off(tmp_path):
    c = _client_with_offers(tmp_path)
    c.get("/", params={"sort": "combined", "q": "", "show_all": "true"})
    assert 'name="show_all" value="true" checked' in c.get("/").text
    c.get("/", params={"sort": "combined", "q": ""})  # Apply with the box unticked
    assert 'name="show_all" value="true" checked' not in c.get("/").text


def test_reset_clears_the_saved_filters(tmp_path):
    c = _client_with_offers(tmp_path)
    c.get("/", params={"q": "tutor"})
    r = c.get("/", params={"reset": "1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    page = c.get("/").text
    assert "Barista" in page and "Maths tutor" in page and "filters saved" not in page


def test_garbage_in_the_cookie_is_ignored(tmp_path):
    c = _client_with_offers(tmp_path)
    c.cookies.set("jw_filters", "sort=<script>&max_commute=abc&evil=1&q=")
    r = c.get("/")
    assert r.status_code == 200 and "<script>alert" not in r.text and "Barista" in r.text
