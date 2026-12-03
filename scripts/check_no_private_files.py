#!/usr/bin/env python3
"""Pre-commit guard: refuse to commit files that hold personal data, secrets or collected data.

Usage: check_no_private_files.py FILE [FILE ...]   (pre-commit passes the staged files)
Exit status 1 and a message if any file is private.
"""

from __future__ import annotations

import fnmatch
import sys
from pathlib import PurePosixPath

PRIVATE_NAMES = ("config.yaml", ".env", "profile.yaml")
PRIVATE_GLOBS = ("*.sqlite", "*.sqlite3", "*.sqlite-*", "*.db", ".env.*")
PRIVATE_DIRS = ("sources_local", "data", "logs")
ALLOWED = {".env.example", "config.example.yaml", "profile.example.yaml"}


def is_private(path: str) -> bool:
    p = PurePosixPath(path.replace("\\", "/"))
    if p.name in ALLOWED:
        return False
    if p.name in PRIVATE_NAMES:
        return True
    if any(fnmatch.fnmatch(p.name, g) for g in PRIVATE_GLOBS):
        return True
    return any(part in PRIVATE_DIRS for part in p.parts[:-1]) or p.parts[0] in PRIVATE_DIRS


def main(argv: list[str]) -> int:
    bad = [f for f in argv if is_private(f)]
    if bad:
        print("Refusing to commit private files (they must stay out of git):", file=sys.stderr)
        for f in bad:
            print(f"  {f}", file=sys.stderr)
        print("Remove them from the index: git restore --staged <file>", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
