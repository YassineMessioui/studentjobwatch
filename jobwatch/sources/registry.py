"""Discover source adapters: built-ins in jobwatch/sources/ and private ones in a local folder.

An adapter is a Python module that exposes
    NAME: str                      # optional; defaults to the module name
    def create(options: dict) -> Source
Local adapters live in a git-ignored directory (default ``sources_local/``); see
docs/writing-a-source.md. A broken local module is logged and skipped, never fatal.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import pkgutil
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import jobwatch.sources as builtin_pkg
from jobwatch.sources.base import Source

log = logging.getLogger(__name__)
_INFRASTRUCTURE = {"base", "polite", "registry"}

SourceFactory = Callable[[dict[str, Any]], Source]


def _factory(module: ModuleType, origin: str) -> tuple[str, SourceFactory] | None:
    create = getattr(module, "create", None)
    if not callable(create):
        log.warning("source module %s has no create(options): ignored", origin)
        return None
    name = getattr(module, "NAME", None) or module.__name__.rsplit(".", 1)[-1].removeprefix(
        "jobwatch_local_"
    )
    return str(name), create


def discover(local_dir: Path | None = None) -> dict[str, SourceFactory]:
    found: dict[str, SourceFactory] = {}
    for info in pkgutil.iter_modules(builtin_pkg.__path__):
        if info.name in _INFRASTRUCTURE or info.name.startswith("_"):
            continue
        entry = _factory(importlib.import_module(f"jobwatch.sources.{info.name}"), info.name)
        if entry:
            found[entry[0]] = entry[1]
    if local_dir and local_dir.is_dir():
        for path in sorted(local_dir.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                spec = importlib.util.spec_from_file_location(f"jobwatch_local_{path.stem}", path)
                if spec is None or spec.loader is None:
                    continue
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
            except Exception:  # noqa: BLE001 - a private adapter must never break the app
                log.exception("could not load local source %s: skipped", path)
                continue
            entry = _factory(module, str(path))
            if entry:
                if entry[0] in found:
                    log.info("local source %r overrides the built-in one", entry[0])
                found[entry[0]] = entry[1]
    return found
