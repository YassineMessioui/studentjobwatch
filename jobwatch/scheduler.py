from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from jobwatch import pause
from jobwatch.config import Settings, catchup_hours, load_config
from jobwatch.pipeline import run_when_online
from jobwatch.store import Store

log = logging.getLogger(__name__)


def _job(settings: Settings, store: Store) -> None:
    if pause.is_paused(settings.data_dir):
        log.info("paused: skipping scheduled run")
        return
    try:
        r = run_when_online(settings, store)
        log.info(
            "scheduled run: seen=%s new=%s notified=%s error=%s", r.seen, r.new, r.notified, r.error
        )
    except Exception:  # noqa: BLE001 - never kill the scheduler
        log.exception("scheduled run crashed")


def start_scheduler(settings: Settings, store: Store) -> BackgroundScheduler:
    """Schedule read from config at startup (changing run times needs a restart)."""
    cfg = load_config(settings.config_path)
    sched = BackgroundScheduler(timezone=cfg.timezone)
    for hhmm in cfg.schedule.runs:
        h, m = hhmm.split(":")
        sched.add_job(
            _job,
            CronTrigger(hour=int(h), minute=int(m)),
            args=[settings, store],
            misfire_grace_time=3600,
            coalesce=True,
            max_instances=1,
        )
    sched.start()
    age = store.hours_since_last_ok_run()
    if age is None or age > catchup_hours(cfg.schedule.runs):
        log.info(
            "last successful run was %s: running now to catch up",
            "never" if age is None else f"{age:.0f} h ago",
        )
        sched.add_job(_job, args=[settings, store], id="catchup")  # no trigger = run right away
    return sched
