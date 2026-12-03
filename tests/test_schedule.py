import plistlib
from pathlib import Path

from jobwatch import launchd
from jobwatch.cli import main
from jobwatch.net import DELAYS, is_online, wait_for_network
from jobwatch.store import Store, now


def test_delays_total_about_ten_minutes():
    assert sum(DELAYS) == 600


def test_wait_succeeds_after_a_few_failures():
    results = iter([False, False, False, True])
    slept = []
    assert wait_for_network(lambda: next(results), slept.append) is True
    assert slept == [30, 60, 120]


def test_wait_gives_up_after_all_retries():
    slept = []
    assert wait_for_network(lambda: False, slept.append) is False
    assert slept == list(DELAYS)


def test_wait_online_immediately_does_not_sleep():
    slept = []
    assert wait_for_network(lambda: True, slept.append) is True and slept == []


def test_is_online_any_probe_counts():
    class C:
        def close(self):
            pass

    def connect(addr, timeout):
        if addr[0] == "1.1.1.1":
            return C()
        raise OSError("down")

    assert is_online(connect) is True
    assert is_online(lambda a, timeout: (_ for _ in ()).throw(OSError())) is False


def test_hours_since_last_ok_run():
    st = Store(":memory:")
    assert st.hours_since_last_ok_run() is None
    rid = st.start_run("x")
    st.finish_run(rid, "error", error="boom")
    assert st.hours_since_last_ok_run() is None  # errors don't count
    rid = st.start_run("x")
    st.finish_run(rid, "ok")
    assert 0 <= st.hours_since_last_ok_run() < 0.01
    st.db.execute("UPDATE runs SET started_at='2020-01-01T00:00:00+00:00' WHERE id=?", (rid,))
    assert st.hours_since_last_ok_run() > 1000
    assert now()  # sanity


def test_offline_is_detected_at_the_first_network_request_and_recorded(tmp_path):
    import yaml

    from jobwatch.config import Settings
    from jobwatch.geo.router import HaversineRouter
    from jobwatch.pipeline import run_once

    class NetSource:
        name = "netsource"

        def fetch(self, q, fetcher, known_ids):
            fetcher.get_listing_page("https://site.test/list")  # needs the network
            return []

    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        yaml.safe_dump(
            {
                "contact_email": "me@mail.test",
                "searches": [
                    {"name": "a", "source": "netsource"},
                    {"name": "b", "source": "netsource"},
                ],
            }
        )
    )
    s = Settings(config_path=cfg, data_dir=tmp_path, _env_file=None)
    st = Store(":memory:")
    checks = []
    r = run_once(
        s,
        st,
        NetSource(),
        geocoder=None,
        router=HaversineRouter(),
        online=lambda: checks.append(1) or False,
    )
    assert "No internet" in r.error
    runs = st.recent_runs()
    assert [x["status"] for x in runs] == ["error", "error"] and "No internet" in runs[0]["error"]
    assert len(checks) == 1  # the second search does not wait again
    assert (
        st.count_fetch_runs("netsource", 24) == 0
    )  # being offline does not use up the daily quota


def test_sources_that_never_touch_the_network_never_check_connectivity(tmp_path):
    import yaml

    from jobwatch.config import Settings
    from jobwatch.geo.router import HaversineRouter
    from jobwatch.pipeline import run_once

    class Local:
        name = "local"

        def fetch(self, q, fetcher, known_ids):
            return []

    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({"searches": [{"name": "a", "source": "local"}]}))
    s = Settings(config_path=cfg, data_dir=tmp_path, _env_file=None)

    def boom():
        raise AssertionError("connectivity must not be checked")

    run_once(s, Store(":memory:"), Local(), geocoder=None, router=HaversineRouter(), online=boom)


def test_process_lock_blocks_second_holder(tmp_path):
    from jobwatch.pipeline import process_lock

    p = tmp_path / "run.lock"
    with process_lock(p) as a:
        assert a is True
        with process_lock(p) as b:
            assert b is False
    with process_lock(p) as c:
        assert c is True


def test_cli_run_if_stale_skips_recent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    st = Store(tmp_path / "jobwatch.db")
    rid = st.start_run("x")
    st.finish_run(rid, "ok")
    assert main(["run", "--if-stale", "12"]) == 0
    assert "skipped" in capsys.readouterr().out


def test_launchd_plists():
    p = launchd.build_plists(Path("/proj"), ["08:30", "18:30"], python="/proj/.venv/bin/python")
    run, catch = p[launchd.RUN_LABEL], p[launchd.CATCHUP_LABEL]
    assert run["StartCalendarInterval"] == [
        {"Hour": 8, "Minute": 30},
        {"Hour": 18, "Minute": 30},
    ]
    assert run["ProgramArguments"][-3:] == ["-m", "jobwatch.cli", "run"]
    assert run["WorkingDirectory"] == "/proj"
    assert catch["RunAtLoad"] is True and catch["ProgramArguments"][-2:] == ["--if-stale", "15"]
    plistlib.loads(plistlib.dumps(run))  # valid plist


def test_pause_resume_flag(tmp_path):
    from jobwatch import pause

    assert pause.is_paused(tmp_path) is False and pause.paused_since(tmp_path) is None
    pause.pause(tmp_path)
    first = pause.paused_since(tmp_path)
    assert pause.is_paused(tmp_path) and first
    pause.pause(tmp_path)  # idempotent, keeps the original timestamp
    assert pause.paused_since(tmp_path) == first
    pause.resume(tmp_path)
    assert pause.is_paused(tmp_path) is False


def test_cli_pause_blocks_run_and_resume_restores(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["pause"]) == 0
    assert "paused" in capsys.readouterr().out
    assert main(["run"]) == 0
    assert "paused: skipping" in capsys.readouterr().out
    assert Store(tmp_path / "jobwatch.db").recent_runs() == []  # nothing ran
    assert main(["resume"]) == 0
    assert (tmp_path / "paused").exists() is False


def test_scheduled_job_skips_when_paused(tmp_path):
    from jobwatch import pause, scheduler
    from jobwatch.config import Settings

    pause.pause(tmp_path)
    st = Store(":memory:")
    scheduler._job(Settings(data_dir=tmp_path, _env_file=None), st)
    assert st.recent_runs() == []


def test_analysis_is_redone_when_the_text_changes(tmp_path):
    import yaml

    from jobwatch.config import AppConfig, Settings
    from jobwatch.llm.runner import analyze_pending
    from jobwatch.models import RawOffer

    (tmp_path / "profile.yaml").write_text(yaml.safe_dump({"summary": "x"}))
    cfg = AppConfig.model_validate(
        {
            "llm": {
                "enabled": True,
                "profile_path": str(tmp_path / "profile.yaml"),
                "min_interval_seconds": 0,
            }
        }
    )

    class LLM:
        calls = 0

        def generate_json(self, *a):
            LLM.calls += 1
            return {
                "verdict": "fits",
                "summary": "s",
                "blockers": [],
                "schedule_fit": "fits",
                "schedule_note": "",
                "to_check": [],
                "contact": {},
            }

    st = Store(":memory:")
    o = RawOffer(
        id="a",
        source="example_fixture",
        url="u",
        title="T",
        company="C",
        contract_type="CDD",
        location_label="X (91)",
        description="short",
    )
    st.upsert_offers([o])
    s = Settings(_env_file=None)
    assert analyze_pending(st, cfg, s, client=LLM())[0] == 1
    assert analyze_pending(st, cfg, s, client=LLM())[0] == 0
    st.db.execute("UPDATE offers SET description=? WHERE id=?", ("much fuller text", "a"))
    st.db.commit()
    assert analyze_pending(st, cfg, s, client=LLM())[0] == 1  # re-analysed on the new text


def test_catchup_hours_follows_the_schedule():
    from jobwatch.config import catchup_hours

    assert catchup_hours(["08:30", "18:30"]) == 15  # longest gap is overnight (14 h) + 1
    assert catchup_hours(["02:30", "06:30", "10:30", "14:30", "18:30", "22:30"]) == 5  # every 4 h
    assert catchup_hours(["12:00"]) == 25  # once a day
    assert catchup_hours([]) == 12
    p = launchd.build_plists(
        Path("/proj"), ["02:30", "06:30", "10:30", "14:30", "18:30", "22:30"], python="/p"
    )
    assert p[launchd.CATCHUP_LABEL]["ProgramArguments"][-2:] == ["--if-stale", "5"]
    assert len(p[launchd.RUN_LABEL]["StartCalendarInterval"]) == 6


def test_healthcheck_command(monkeypatch):
    import urllib.error
    import urllib.request

    from jobwatch.cli import _healthcheck

    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: object())
    assert _healthcheck(8000) == 0

    def password_prompt(*a, **k):
        raise urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", password_prompt)
    assert _healthcheck(8000) == 0  # a password prompt still means "up"

    def server_error(*a, **k):
        raise urllib.error.HTTPError("u", 500, "boom", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(urllib.request, "urlopen", server_error)
    assert _healthcheck(8000) == 1

    def refused(*a, **k):
        raise ConnectionRefusedError()

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    assert _healthcheck(8000) == 1
