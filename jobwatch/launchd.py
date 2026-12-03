"""macOS launchd integration: let the OS schedule runs (missed runs are made up after sleep)."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from jobwatch.config import catchup_hours

RUN_LABEL = "com.jobwatch.run"
CATCHUP_LABEL = "com.jobwatch.catchup"
AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"


def build_plists(project_dir: Path, runs: list[str], python: str | None = None) -> dict[str, dict]:
    """Two agents: calendar runs (launchd runs a missed one on wake) and a login catch-up."""
    py = python or sys.executable
    stale = catchup_hours(runs)
    logs = project_dir / "data" / "logs"
    base = {
        "WorkingDirectory": str(project_dir),  # config.yaml / .env / data/ are relative to this
        "ProcessType": "Background",
    }
    calendar = []
    for hhmm in runs:
        h, m = hhmm.split(":")
        calendar.append({"Hour": int(h), "Minute": int(m)})
    return {
        RUN_LABEL: {
            "Label": RUN_LABEL,
            **base,
            "ProgramArguments": [py, "-m", "jobwatch.cli", "run"],
            "StartCalendarInterval": calendar,
            "StandardOutPath": str(logs / "launchd.log"),
            "StandardErrorPath": str(logs / "launchd.err"),
        },
        CATCHUP_LABEL: {
            "Label": CATCHUP_LABEL,
            **base,
            # at login/boot: run only if the last successful run is older than the longest gap + 1 h
            "ProgramArguments": [py, "-m", "jobwatch.cli", "run", "--if-stale", f"{stale:g}"],
            "RunAtLoad": True,
            "StandardOutPath": str(logs / "launchd.log"),
            "StandardErrorPath": str(logs / "launchd.err"),
        },
    }


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(project_dir: Path, runs: list[str], agents_dir: Path = AGENTS_DIR) -> list[Path]:
    (project_dir / "data" / "logs").mkdir(parents=True, exist_ok=True)
    agents_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for label, plist in build_plists(project_dir, runs).items():
        path = agents_dir / f"{label}.plist"
        path.write_bytes(plistlib.dumps(plist))
        _launchctl("bootout", f"{_domain()}/{label}")  # replace an older version, ignore errors
        r = _launchctl("bootstrap", _domain(), str(path))
        if r.returncode != 0:
            raise RuntimeError(f"launchctl bootstrap {label} failed: {r.stderr.strip()}")
        written.append(path)
    return written


def uninstall(agents_dir: Path = AGENTS_DIR) -> list[Path]:
    removed = []
    for label in (RUN_LABEL, CATCHUP_LABEL):
        _launchctl("bootout", f"{_domain()}/{label}")
        path = agents_dir / f"{label}.plist"
        if path.exists():
            path.unlink()
            removed.append(path)
    return removed


def status() -> str:
    lines = []
    for label in (RUN_LABEL, CATCHUP_LABEL):
        r = _launchctl("print", f"{_domain()}/{label}")
        if r.returncode != 0:
            lines.append(f"{label}: not loaded")
            continue
        info = {
            k.strip(): v.strip()
            for k, _, v in (ln.partition("=") for ln in r.stdout.splitlines() if "=" in ln)
        }
        lines.append(
            f"{label}: loaded, state={info.get('state', '?')}, "
            f"runs={info.get('runs', '?')}, last exit={info.get('last exit code', '?')}"
        )
    return "\n".join(lines)
