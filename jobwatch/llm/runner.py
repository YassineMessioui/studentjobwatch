"""Analyse offers that have no up-to-date analysis (called from the pipeline and the CLI).

Everything that happens here is logged (INFO per offer, WARNING/ERROR for problems) and recorded
as a row with source "llm" in the runs table, so it shows on the Runs page and in `docker logs`.
"""

from __future__ import annotations

import json
import logging
import time

from jobwatch.config import AppConfig, Settings
from jobwatch.filters import passes_pre
from jobwatch.llm.analyze import PROMPT_VERSION, analyze_offer
from jobwatch.llm.gemini import GeminiClient, LlmAuthError, LlmError
from jobwatch.llm.profile import fingerprint, load_profile
from jobwatch.store import Store

log = logging.getLogger(__name__)


def current_fingerprint(cfg: AppConfig, profile: str) -> str:
    return fingerprint(profile, cfg.llm.model, PROMPT_VERSION, cfg.llm.language)


def offer_fingerprint(fp: str, row) -> str:
    """Re-analyse an offer when its text changed (e.g. after a fuller re-fetch)."""
    return fingerprint(fp, row["description"] or "", row["hours_label"] or "")


def skip_reason(row, cfg: AppConfig) -> str:
    """Why an offer is NOT sent to the AI ('' when it is eligible). Shown in the UI and logs."""
    if row["hidden"]:
        return "hidden by you"
    if row["expired"]:
        return "expired"
    h = row["weekly_hours"]
    if h is not None and h > cfg.filters.max_weekly_hours:
        return f"{h:g} h/week is above your {cfg.filters.max_weekly_hours:g} h limit"
    if not passes_pre(row, cfg.filters):
        return "matches an excluded keyword"
    return ""


def _record(
    store: Store, status: str, seen: int = 0, new: int = 0, error: str | None = None
) -> None:
    rid = store.start_run("llm")
    store.finish_run(rid, status, seen=seen, new=new, error=error)


def _problem(store: Store, msg: str) -> tuple[int, str]:
    log.error("AI analysis: %s", msg)
    _record(store, "error", error=msg)
    return 0, msg


def analyze_pending(
    store: Store,
    cfg: AppConfig,
    settings: Settings,
    client=None,
    sleep=time.sleep,
    limit: int | None = None,
    force: bool = False,
) -> tuple[int, str | None]:
    """Returns (analysed_count, error_or_None). A no-op when llm.enabled is false."""
    if not cfg.llm.enabled:
        log.info("AI analysis: disabled (llm.enabled is false)")
        return 0, None
    profile = load_profile(cfg.llm.profile_path)
    if not profile:
        return _problem(
            store,
            f"profile not found or empty: {cfg.llm.profile_path.resolve()} "
            "(in Docker, mount it into the container: see docker-compose.yml)",
        )
    if client is None:
        if not settings.gemini_api_key:
            return _problem(store, "GEMINI_API_KEY is not set in this environment")
        client = GeminiClient(settings.gemini_api_key, cfg.llm.model)

    fp = current_fingerprint(cfg, profile)
    cap = limit if limit is not None else cfg.llm.max_per_run
    todo: list = []
    skipped: dict[str, int] = {}
    up_to_date = 0
    for r in store.all_offers():
        why = skip_reason(r, cfg)
        if why:
            key = "over your hours limit" if "above your" in why else why
            skipped[key] = skipped.get(key, 0) + 1
        elif not force and store.analysis_fingerprint(r["source"], r["id"]) == offer_fingerprint(
            fp, r
        ):
            up_to_date += 1
        else:
            todo.append(r)
    todo.sort(key=lambda r: r["first_seen_at"] or "", reverse=True)  # newest first
    skipped_txt = ", ".join(f"{n} {k}" for k, n in skipped.items()) or "none"
    if not todo:
        log.info(
            "AI analysis: nothing to analyse (%d already analysed, skipped by filters: %s)",
            up_to_date,
            skipped_txt,
        )
        return 0, None
    batch = todo[:cap]
    log.info(
        "AI analysis: %d offers to analyse with %s (analysing %d now, cap %d per run; "
        "%d already analysed; skipped by filters: %s)",
        len(todo),
        cfg.llm.model,
        len(batch),
        cap,
        up_to_date,
        skipped_txt,
    )
    rid = store.start_run("llm")
    done, failed, error = 0, 0, None
    for i, row in enumerate(batch):
        if i:
            sleep(cfg.llm.min_interval_seconds)
        label = f"{i + 1}/{len(batch)} {row['source']}:{row['id'][:12]} {row['title'][:50]!r}"
        t0 = time.monotonic()
        try:
            a = analyze_offer(client, profile, cfg, row)
        except LlmAuthError as e:
            error = f"stopped after {done} offers: {e}"
            log.error(
                "AI analysis %s: %s (not retrying; check GEMINI_API_KEY and llm.model)", label, e
            )
            break
        except LlmError as e:
            failed += 1
            log.warning("AI analysis %s FAILED: %s (will retry on the next run)", label, e)
            continue
        store.save_analysis(
            row["source"],
            row["id"],
            offer_fingerprint(fp, row),
            cfg.llm.model,
            a.verdict,
            json.dumps(a.to_dict()),
        )
        done += 1
        log.info(
            "AI analysis %s -> %s (%d requirements, %d blockers, %d contact items, %.1fs)",
            label,
            a.verdict,
            len(a.requirements),
            len(a.blockers),
            sum(len(a.contact.get(k, [])) for k in ("phones", "emails", "websites")),
            time.monotonic() - t0,
        )
    remaining = len(todo) - done - failed
    if failed and not error:
        error = f"{failed} failed (will retry next run)"
    log.info(
        "AI analysis done: analysed=%d failed=%d still waiting=%d%s",
        done,
        failed,
        max(remaining, 0),
        f" ERROR: {error}" if error else "",
    )
    store.finish_run(
        rid, "error" if (done == 0 and error) else "ok", seen=len(todo), new=done, error=error
    )
    return done, error
