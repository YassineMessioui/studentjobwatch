"""One fetch → store → filter → commute → score → notify cycle."""

from __future__ import annotations

import fcntl
import json
import logging
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from jobwatch import __version__
from jobwatch.config import AppConfig, Settings, load_config
from jobwatch.filters import passes_post, passes_pre
from jobwatch.geo.geocode import Geocoder
from jobwatch.geo.router import FallbackRouter, HaversineRouter, PrimRouter, Router
from jobwatch.models import SourceQuery
from jobwatch.notify.base import Notifier
from jobwatch.notify.email import EmailNotifier
from jobwatch.scoring import Scored, is_disqualified, score_offer
from jobwatch.sources.base import Source, SourceError
from jobwatch.sources.polite import MAX_PAGES_PER_QUERY, PoliteFetcher, PolitenessError, StoreQuota
from jobwatch.sources.registry import discover
from jobwatch.store import Store

log = logging.getLogger(__name__)
MODE = "transit"
_run_lock = threading.Lock()


@contextmanager
def process_lock(path: Path):
    """Cross-process lock so launchd, `jobwatch serve` and the CLI never run at the same time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "w")  # noqa: SIM115 - held for the duration of the context
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
    finally:
        f.close()


def lock_path(settings: Settings) -> Path:
    return settings.data_dir / "run.lock"


def user_agent(cfg: AppConfig, settings: Settings) -> str:
    """Best-effort UA for the geocoder (adapters get a validated one from PoliteFetcher)."""
    contact = cfg.contact_email or settings.mail_from or "unset"
    return f"JobWatch/{__version__} (personal use; contact: {contact})"


def depart_time(hints: list[str], tz: str) -> datetime:
    now = datetime.now(ZoneInfo(tz)).replace(tzinfo=None)
    weekend = any(h in hints for h in ("week-end", "samedi", "dimanche"))
    target_wd, hh, mm = (5, 9, 0) if weekend else (None, 17, 30)
    d = now
    for _ in range(8):
        d = (d + timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if (target_wd is None and d.weekday() < 5) or d.weekday() == target_wd:
            return d
    return d


def make_router(settings: Settings) -> Router:
    prim = (
        PrimRouter(settings.prim_api_key, settings.prim_base_url, settings.prim_auth_style)
        if settings.prim_api_key
        else None
    )
    return FallbackRouter(prim, HaversineRouter())


def score_all(
    store: Store,
    cfg: AppConfig,
    geocoder: Geocoder | None,
    router: Router | None,
    compute: bool = True,
    apply_pre: bool = True,
) -> list[Scored]:
    """Apply filters to every stored offer and return scored survivors (re-evaluated each call).
    Commute is computed (and cached 30 days) only for offers passing the cheap filters."""
    home = None
    if compute:
        if cfg.home.lat is not None and cfg.home.lon is not None:
            home = (cfg.home.lat, cfg.home.lon, None)  # coordinates given: no geocoding request
        elif geocoder and cfg.home_address:
            home = geocoder.geocode(cfg.home_address)
    analyses = store.analyses()
    out: list[Scored] = []
    for row in store.all_offers():
        if apply_pre and not passes_pre(row, cfg.filters, include_inactive=True):
            continue
        active = not (row["hidden"] or row["expired"])
        commute = store.get_commute(row["source"], row["id"], MODE)
        if compute and active and commute is None and home and geocoder and router:
            lat, lon = row["lat"], row["lon"]
            if lat is None:
                g = geocoder.geocode_offer_location(row["location_label"])
                if g:
                    lat, lon, pc = g
                    store.set_location(row["source"], row["id"], lat, lon, pc)
            if lat is not None:
                hints = json.loads(row["schedule_hints"] or "[]")
                c = router.travel_minutes(
                    (home[0], home[1]), (lat, lon), MODE, depart_time(hints, cfg.timezone)
                )
                if c:
                    store.put_commute(
                        row["source"], row["id"], MODE, c.minutes, c.transfers, c.estimate
                    )
                    commute = store.get_commute(row["source"], row["id"], MODE)
        out.append(score_offer(row, commute, cfg, analyses.get((row["source"], row["id"]))))
    return out


@dataclass
class RunResult:
    seen: int = 0
    new: int = 0
    notified: int = 0
    error: str | None = None


def run_once(
    settings: Settings,
    store: Store,
    source: Source | None = None,
    geocoder: Geocoder | None = None,
    router: Router | None = None,
    notifier: Notifier | None = None,
    llm_client=None,
) -> RunResult:
    if not _run_lock.acquire(blocking=False):
        return RunResult(error="a run is already in progress")
    try:
        with process_lock(lock_path(settings)) as got:
            if not got:
                return RunResult(error="another JobWatch process is already running")
            return _run(settings, store, source, geocoder, router, notifier, llm_client)
    finally:
        _run_lock.release()


def run_when_online(settings: Settings, store: Store, wait=None, **kw) -> RunResult:
    """run_once, but first wait (up to ~10 min) for the internet; a give-up is recorded in runs."""
    from jobwatch.net import wait_for_network

    if not (wait or wait_for_network)():
        msg = "No internet connection (retried for about 10 minutes)"
        rid = store.start_run("network")
        store.finish_run(rid, "error", error=msg)
        log.error(msg)
        return RunResult(error=msg)
    return run_once(settings, store, **kw)


def is_running(settings: Settings | None = None) -> bool:
    if _run_lock.locked():
        return True
    if settings is None:
        return False
    with process_lock(lock_path(settings)) as got:
        return not got


def run_in_background(settings: Settings, store: Store) -> bool:
    """Start a run in a worker thread. The lock is taken *before* returning, so
    is_running() is already true when the caller answers (no race for the UI)."""
    if not _run_lock.acquire(blocking=False):
        return False

    def work() -> None:
        try:
            with process_lock(lock_path(settings)) as got:
                if got:
                    _run(settings, store, None, None, None, None, None)
                else:
                    log.warning("another JobWatch process is already running")
        except Exception:  # noqa: BLE001 - never leave the lock held
            log.exception("background run crashed")
        finally:
            _run_lock.release()

    threading.Thread(target=work, daemon=True).start()
    return True


def _run(  # noqa: C901
    settings, store, override, geocoder, router, notifier, llm_client=None
) -> RunResult:
    result = RunResult()
    try:
        cfg = load_config(settings.config_path)
    except Exception as e:  # noqa: BLE001 - config errors must not crash the scheduler
        log.exception("config error")
        rid = store.start_run("-")
        store.finish_run(rid, "error", error=f"config: {e}")
        return RunResult(error=str(e))

    available = discover(cfg.sources_dir)
    sources: dict[str, Source] = {}
    fetchers: dict[str, PoliteFetcher] = {}

    def source_for(name: str) -> Source:
        if override is not None:
            return override
        if name not in sources:
            factory = available.get(name)
            if factory is None:
                raise SourceError(f"unknown source {name!r} (available: {sorted(available)})")
            sources[name] = factory(cfg.source_options.get(name, {}))
        return sources[name]

    def fetcher_for(name: str) -> PoliteFetcher:
        if (
            name not in fetchers
        ):  # the limits are clamped inside PoliteFetcher; config can only tighten
            fetchers[name] = PoliteFetcher(
                name,
                cfg.contact_email or settings.mail_from,
                quota=StoreQuota(store),
                min_delay=cfg.schedule.delay_seconds,
                max_pages=cfg.schedule.max_pages,
            )
        return fetchers[name]

    geocoder = geocoder or Geocoder(store, user_agent=user_agent(cfg, settings))
    router = router or make_router(settings)
    if notifier is None and cfg.notify.email_to and settings.smtp_host:
        notifier = EmailNotifier(settings, cfg.notify.email_to, cfg)

    for search in cfg.searches:
        try:
            source = source_for(search.source)
        except SourceError as e:
            log.error("search %r: %s", search.name, e)
            rid = store.start_run(f"{search.source}:{search.name}")
            store.finish_run(rid, "error", error=str(e))
            result.error = str(e)
            continue
        rid = store.start_run(f"{source.name}:{search.name}")
        q = SourceQuery(
            search.name,
            search.params,
            search.contract_types,
            min(cfg.schedule.max_pages, MAX_PAGES_PER_QUERY),
        )
        fetcher = fetcher_for(source.name)
        fetcher.start_query()
        try:
            offers = source.fetch(q, fetcher, store.known_ids(source.name))
        except PolitenessError as e:  # a politeness rule stopped the fetch: not a failure
            log.warning("search %r skipped by a politeness rule: %s", search.name, e)
            store.finish_run(rid, "skipped", error=str(e))
            continue
        except Exception as e:  # noqa: BLE001
            log.exception("fetch failed")
            store.finish_run(rid, "error", error=str(e))
            result.error = str(e)
            continue
        prev = store.last_ok_seen(f"{source.name}:{search.name}")
        if not offers and prev > 0:
            msg = (
                f"Search '{search.name}' returned 0 offers but the previous run had {prev}. "
                "The page structure may have changed."
            )
            store.finish_run(rid, "error", error=msg)
            result.error = msg
            _safe(lambda m=msg: notifier and notifier.alert("0 offers parsed", m))
            continue
        new = store.upsert_offers(offers)
        if offers:
            store.mark_missed(source.name, {o.id for o in offers})
        store.finish_run(
            rid,
            "ok",
            pages=min(q.max_pages, max(1, -(-len(offers) // 15))),
            seen=len(offers),
            new=len(new),
        )
        result.seen += len(offers)
        result.new += len(new)

    try:
        from jobwatch.llm.runner import analyze_pending

        n_ai, ai_err = analyze_pending(store, cfg, settings, client=llm_client)
        if n_ai:
            log.info("AI analysis: %d offers analysed", n_ai)
        if ai_err:
            log.warning(ai_err)
            result.error = result.error or ai_err
    except Exception:  # noqa: BLE001 - the AI step is optional and must never block alerts
        log.exception("AI analysis failed")

    try:
        scored_all = [
            s
            for s in score_all(store, cfg, geocoder, router)
            if passes_post(s, cfg.filters) and not s.row["hidden"] and not s.row["expired"]
        ]
        scored = [s for s in scored_all if not is_disqualified(s)]
    except Exception as e:  # noqa: BLE001
        log.exception("scoring failed")
        result.error = str(e)
        return result
    if notifier:
        done = store.notified(notifier.channel)
        todo = sorted(
            (s for s in scored if (s.row["source"], s.row["id"]) not in done),
            key=lambda s: -s.combined,
        )
        notifier.skipped = sum(
            1
            for s in scored_all
            if is_disqualified(s) and (s.row["source"], s.row["id"]) not in done
        )
        if todo:
            try:
                notifier.send(todo)
                store.mark_notified(
                    [(s.row["source"], s.row["id"]) for s in todo], notifier.channel
                )
                result.notified = len(todo)
            except Exception as e:  # noqa: BLE001
                log.exception("notification failed")
                result.error = f"notify: {e}"
    return result


def _safe(fn) -> None:
    try:
        fn()
    except Exception:  # noqa: BLE001
        log.exception("alert failed")
