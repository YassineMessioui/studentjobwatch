from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from jobwatch import pause
from jobwatch.config import Settings, load_config
from jobwatch.filters import filter_reasons, matches_keywords
from jobwatch.llm.runner import skip_reason
from jobwatch.pipeline import is_running, run_in_background, score_all
from jobwatch.scoring import sort_scored
from jobwatch.store import Store
from jobwatch.text import days_ago, hours_cells, hours_summary, total_hours

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
TEMPLATES.env.globals.update(
    hours_summary=hours_summary,
    hours_cells=hours_cells,
    total_hours=total_hours,
    days_ago=days_ago,
)
_basic = HTTPBasic(auto_error=False)


FILTER_COOKIE = "jw_filters"
FILTER_KEYS = ("sort", "q", "max_commute", "show_expired", "show_all")
SORT_KEYS = ("combined", "commute", "availability", "newest")


def saved_filters(request: Request) -> dict[str, str]:
    """The filters remembered in the browser's cookie (unknown keys are ignored)."""
    raw = request.cookies.get(FILTER_COOKIE, "")
    return {k: v[0] for k, v in parse_qs(raw).items() if k in FILTER_KEYS and v}


def create_app(settings: Settings, store: Store) -> FastAPI:
    app = FastAPI(title="JobWatch")

    def auth(creds: HTTPBasicCredentials | None = Depends(_basic)) -> None:
        if not settings.web_password:
            return
        ok = (
            creds
            and secrets.compare_digest(creds.password.encode(), settings.web_password.encode())
            and secrets.compare_digest(creds.username.encode(), settings.web_user.encode())
        )
        if not ok:
            raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})

    @app.get("/")
    def index(
        request: Request,
        sort: str = "combined",
        q: str = "",
        max_commute: float | None = None,
        show_expired: bool = False,
        show_all: bool = False,
        _=Depends(auth),
    ):
        # The filters are remembered in a cookie: submitting them saves them, a bare visit restores
        # them, and /?reset=1 clears them.
        if "reset" in request.query_params:
            redirect = RedirectResponse("/", status_code=303)
            redirect.delete_cookie(FILTER_COOKIE, path="/")
            return redirect
        explicit = any(k in request.query_params for k in FILTER_KEYS)
        filters_saved = explicit
        if not explicit:
            saved = saved_filters(request)
            if saved:
                filters_saved = True
                sort = saved["sort"] if saved.get("sort") in SORT_KEYS else sort
                q = saved.get("q", q)
                try:
                    max_commute = float(saved["max_commute"]) if "max_commute" in saved else None
                except ValueError:
                    max_commute = None
                show_expired = saved.get("show_expired") == "true"
                show_all = saved.get("show_all") == "true"
        cfg = load_config(settings.config_path)
        f = cfg.filters.model_copy()
        if max_commute is not None:
            f.max_commute_minutes = max_commute
        items = []
        n_filtered = 0
        stored = len(store.all_offers())
        reasons: dict[tuple[str, str], list[str]] = {}
        for s in score_all(store, cfg, None, None, compute=False, apply_pre=False):
            r = s.row
            if r["hidden"] or (r["expired"] and not show_expired):
                continue
            if q and q.lower() not in f"{r['title']} {r['company']} {r['description']}".lower():
                continue
            why = filter_reasons(s, f)
            if why and not show_all:
                n_filtered += 1
                continue
            reasons[(r["source"], r["id"])] = why
            items.append(s)
        # commute data is attached by score_all from the cache; recompute scores w/ override
        items = sort_scored(items, sort)
        ai_wait: dict[tuple[str, str], str] = {}
        ai_problem = ""
        if cfg.llm.enabled:
            for s in items:
                if s.analysis is None:
                    ai_wait[(s.row["source"], s.row["id"])] = skip_reason(s.row, cfg) or (
                        "waiting: it is analysed on the next run (or now with `jobwatch analyze`)"
                    )
            last = store.last_run("llm")
            if last and last["status"] == "error":
                ai_problem = last["error"] or "the last AI analysis run failed"
        cutoff = (datetime.now().astimezone() - timedelta(days=1)).isoformat()
        response = TEMPLATES.TemplateResponse(
            request,
            "index.html",
            {
                "filters_saved": filters_saved,
                "items": items,
                "stored": stored,
                "n_filtered": n_filtered,
                "reasons": reasons,
                "ai_wait": ai_wait,
                "yearly_cap": cfg.yearly_hours_cap,
                "ai_problem": ai_problem,
                "sort": sort,
                "q": q,
                "max_commute": f.max_commute_minutes,
                "show_expired": show_expired,
                "show_all": show_all,
                "cutoff": cutoff,
                "keyword_ok": matches_keywords,
            },
        )
        if explicit:
            state = {
                "sort": sort,
                "q": q,
                "show_expired": str(show_expired).lower(),
                "show_all": str(show_all).lower(),
            }
            if max_commute is not None:
                state["max_commute"] = f"{max_commute:g}"
            response.set_cookie(
                FILTER_COOKIE,
                urlencode(state),
                max_age=365 * 24 * 3600,
                httponly=True,
                samesite="lax",
                path="/",
            )
        return response

    TEMPLATES.env.globals["is_paused"] = lambda: pause.is_paused(settings.data_dir)
    TEMPLATES.env.globals["paused_since"] = lambda: (pause.paused_since(settings.data_dir) or "")[
        :10
    ]

    @app.post("/pause")
    def pause_now(_=Depends(auth)):
        pause.pause(settings.data_dir)
        return RedirectResponse("/run", status_code=303)

    @app.post("/resume")
    def resume_now(_=Depends(auth)):
        pause.resume(settings.data_dir)
        return RedirectResponse("/run", status_code=303)

    def wants_json(request: Request) -> bool:
        return request.headers.get("x-requested-with") == "fetch"

    @app.post("/hide")
    def hide(request: Request, source: str = Form(...), offer_id: str = Form(...), _=Depends(auth)):
        store.set_hidden(source, offer_id, True)
        if wants_json(request):
            return JSONResponse({"ok": True})
        return RedirectResponse("/", status_code=303)

    @app.post("/unhide")
    def unhide(
        request: Request, source: str = Form(...), offer_id: str = Form(...), _=Depends(auth)
    ):
        store.set_hidden(source, offer_id, False)
        if wants_json(request):
            return JSONResponse({"ok": True})
        return RedirectResponse("/", status_code=303)

    @app.get("/run")
    def runs(request: Request, _=Depends(auth)):
        return TEMPLATES.TemplateResponse(request, "runs.html", {"runs": store.recent_runs()})

    @app.get("/runs")
    def runs_old_url(_=Depends(auth)):
        return RedirectResponse("/run", status_code=307)

    @app.get("/runs/table")
    def runs_table(request: Request, _=Depends(auth)):
        """HTML fragment polled by the runs page while a run is in progress."""
        return TEMPLATES.TemplateResponse(request, "runs_table.html", {"runs": store.recent_runs()})

    @app.get("/status")
    def status(_=Depends(auth)):
        return JSONResponse({"running": is_running(settings), "version": store.data_version()})

    @app.post("/run")
    def run_now(request: Request, _=Depends(auth)):
        if pause.is_paused(settings.data_dir):
            if wants_json(request):
                return JSONResponse({"started": False, "paused": True, "running": False})
            return RedirectResponse("/run", status_code=303)
        started = run_in_background(settings, store)
        if wants_json(request):
            return JSONResponse({"started": started, "running": is_running(settings)})
        return RedirectResponse("/run", status_code=303)

    return app
