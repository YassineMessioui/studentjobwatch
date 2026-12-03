from __future__ import annotations

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

from jobwatch.config import Settings, load_config
from jobwatch.store import Store


def _setup_logging(settings: Settings) -> None:
    logs = settings.data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handlers: list[logging.Handler] = [
        logging.StreamHandler(sys.stdout),
        RotatingFileHandler(logs / "jobwatch.log", maxBytes=1_000_000, backupCount=3),
    ]
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)


def _healthcheck(port: int) -> int:
    """200 = up; 401 (password prompt) also means the app is up."""
    import urllib.error
    import urllib.request

    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=4)
    except urllib.error.HTTPError as e:
        return 0 if e.code == 401 else 1
    except Exception:  # noqa: BLE001 - any failure means unhealthy
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="jobwatch")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rn = sub.add_parser("run", help="one fetch + notify cycle")
    rn.add_argument(
        "--if-stale",
        type=float,
        metavar="HOURS",
        help="skip unless the last successful run is older than HOURS (or there was none)",
    )
    rn.add_argument(
        "--no-network-wait",
        action="store_true",
        help="fail immediately if offline instead of retrying for ~10 minutes",
    )
    sv = sub.add_parser("serve")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument(
        "--with-scheduler",
        action="store_true",
        help="also run the built-in scheduler (off by default: launchd schedules the runs)",
    )
    hc = sub.add_parser("healthcheck", help="exit 0 if the local web server answers (for Docker)")
    hc.add_argument("--port", type=int, default=8000)
    pz = sub.add_parser("pause", help="I found a job: stop runs, emails and scraping")
    pz.add_argument(
        "--uninstall-schedule", action="store_true", help="also remove the launchd jobs"
    )
    sub.add_parser("resume", help="start running again after a pause")
    an = sub.add_parser("analyze", help="AI-read offers that have no analysis yet")
    an.add_argument("--limit", type=int, default=None, help="max offers to analyse now")
    an.add_argument("--force", action="store_true", help="re-analyse everything")
    sub.add_parser("llm-test", help="check the Gemini key/model with one tiny request")
    ld = sub.add_parser("launchd", help="let macOS launchd schedule the runs")
    ld.add_argument("action", choices=["install", "uninstall", "status"])
    te = sub.add_parser("test-email")
    te.add_argument(
        "--offers", type=int, default=0, help="send a sample digest with N fixture offers"
    )
    pe = sub.add_parser("preview-email", help="render the digest to data/preview.html and open it")
    pe.add_argument("--offers", type=int, default=3)
    pe.add_argument("--no-open", action="store_true")
    g = sub.add_parser("geocode")
    g.add_argument("address")
    args = ap.parse_args(argv)

    if args.cmd == "healthcheck":
        return _healthcheck(args.port)

    settings = Settings()
    _setup_logging(settings)
    store = Store(settings.data_dir / "jobwatch.db")

    if args.cmd in ("pause", "resume"):
        from jobwatch import pause as pause_mod

        if args.cmd == "pause":
            pause_mod.pause(settings.data_dir)
            print("JobWatch is paused: no runs, no scraping, no emails. Congratulations!")
            if args.uninstall_schedule:
                from jobwatch import launchd

                for p in launchd.uninstall():
                    print(f"removed {p}")
            else:
                print(
                    "(The launchd jobs still fire but do nothing. Remove them with: jobwatch launchd uninstall)"
                )
            print("Undo with: jobwatch resume")
        else:
            pause_mod.resume(settings.data_dir)
            print(
                "JobWatch is running again. (If you removed the schedule: jobwatch launchd install)"
            )
        return 0
    if args.cmd == "run":
        from jobwatch import pause as pause_mod
        from jobwatch.net import is_online
        from jobwatch.pipeline import run_once

        if pause_mod.is_paused(settings.data_dir):
            print("paused: skipping (use 'jobwatch resume' to start again)")
            return 0

        if args.if_stale is not None:
            age = store.hours_since_last_ok_run()
            if age is not None and age < args.if_stale:
                print(f"skipped: last successful run was {age:.1f} h ago (< {args.if_stale:g} h)")
                return 0
        r = (
            run_once(settings, store, online=is_online)
            if args.no_network_wait
            else run_once(settings, store)
        )
        print(f"seen={r.seen} new={r.new} notified={r.notified} error={r.error}")
        return 1 if r.error else 0
    if args.cmd == "serve":
        import uvicorn

        if not settings.web_password.isascii():
            sys.exit(
                "WEB_PASSWORD must use plain ASCII characters (browsers' basic auth requires it)."
            )
        from jobwatch.scheduler import start_scheduler
        from jobwatch.web.app import create_app

        if args.with_scheduler:
            start_scheduler(settings, store)
        uvicorn.run(create_app(settings, store), host=args.host, port=args.port)
        return 0
    if args.cmd in ("analyze", "llm-test"):
        from jobwatch.llm.gemini import GeminiClient, LlmError
        from jobwatch.llm.runner import analyze_pending

        cfg = load_config(settings.config_path)
        if args.cmd == "llm-test":
            if not settings.gemini_api_key:
                sys.exit("GEMINI_API_KEY is not set in .env")
            try:
                out = GeminiClient(settings.gemini_api_key, cfg.llm.model, retries=1).generate_json(
                    "Answer with JSON only.",
                    'Is "Cours de maths a domicile, le soir" a part-time job? Answer {"part_time": true|false}.',
                    {
                        "type": "OBJECT",
                        "properties": {"part_time": {"type": "BOOLEAN"}},
                        "required": ["part_time"],
                    },
                )
            except LlmError as e:
                hint = (
                    "\nThe endpoint and key look fine: this model is overloaded or slow right now."
                    "\nTry again later, or set llm.model: gemini-3.5-flash-lite in config.yaml."
                    if ("503" in str(e) or "timed out" in str(e) or "429" in str(e))
                    else ""
                )
                sys.exit(f"Gemini call failed ({cfg.llm.model}): {e}{hint}")
            print(f"OK ({cfg.llm.model}): {out}")
            return 0
        if not cfg.llm.enabled:
            sys.exit(
                "AI analysis is off: set llm.enabled: true in config.yaml (see profile.example.yaml)"
            )
        n, err = analyze_pending(store, cfg, settings, limit=args.limit, force=args.force)
        print(f"analysed {n} offers" + (f"; {err}" if err else ""))
        return 1 if err else 0
    if args.cmd == "launchd":
        from pathlib import Path

        from jobwatch import launchd

        if args.action == "install":
            runs = load_config(settings.config_path).schedule.runs
            for p in launchd.install(Path.cwd(), runs):
                print(f"installed {p}")
            print(
                f"runs at {', '.join(runs)} (and a catch-up at login if the last run is older than the longest gap + 1 h)"
            )
        elif args.action == "uninstall":
            for p in launchd.uninstall():
                print(f"removed {p}")
        else:
            print(launchd.status())
        return 0
    if args.cmd in ("test-email", "preview-email"):
        from jobwatch.config import AppConfig
        from jobwatch.notify.digest import build_digest, build_message, render
        from jobwatch.notify.email import EmailNotifier
        from jobwatch.notify.preview import FIXTURES, fixture_scored

        try:
            cfg = load_config(settings.config_path)
        except FileNotFoundError:
            cfg = AppConfig()
        n = max(1, min(args.offers, len(FIXTURES))) if args.cmd == "preview-email" else args.offers
        if args.cmd == "preview-email":
            scored = fixture_scored(n, cfg)
            digest = build_digest(scored, cfg, settings)
            html, text = render(digest)
            preview_path = settings.data_dir / "preview.html"
            preview_path.parent.mkdir(parents=True, exist_ok=True)
            preview_path.write_text(html)
            (settings.data_dir / "preview.txt").write_text(text)
            print(f"subject: {digest.subject}\nwrote {preview_path}")
            if not args.no_open:
                import webbrowser

                webbrowser.open(preview_path.resolve().as_uri())
            return 0
        notifier = EmailNotifier(settings, cfg.notify.email_to, cfg)
        if n:
            n = min(n, len(FIXTURES))
            msg = build_message(fixture_scored(n, cfg), cfg, settings, cfg.notify.email_to)
            notifier._deliver(msg)
            print(f"sent sample digest ({n} {'offer' if n == 1 else 'offers'}): {msg['Subject']}")
        else:
            notifier.alert("test", "JobWatch test email OK.")
            print("sent")
        return 0
    if args.cmd == "geocode":
        from jobwatch.geo.geocode import Geocoder

        res = Geocoder(store).geocode(args.address)
        print(res if res else "no result")
        return 0 if res else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
