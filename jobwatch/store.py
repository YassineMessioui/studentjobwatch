from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobwatch.models import RawOffer

SCHEMA = """
CREATE TABLE IF NOT EXISTS offers (
  source TEXT NOT NULL, id TEXT NOT NULL, url TEXT, title TEXT, company TEXT,
  contract_type TEXT, location_label TEXT, postcode TEXT, lat REAL, lon REAL,
  hours_label TEXT, weekly_hours REAL, schedule_hints TEXT, salary_label TEXT,
  description TEXT, published_at TEXT, first_seen_at TEXT, last_seen_at TEXT,
  missed_runs INTEGER DEFAULT 0, expired INTEGER DEFAULT 0, hidden INTEGER DEFAULT 0,
  origin_url TEXT, contact TEXT,
  PRIMARY KEY (source, id));
CREATE TABLE IF NOT EXISTS commutes (
  offer_source TEXT, offer_id TEXT, mode TEXT, minutes REAL, transfers INTEGER,
  estimate INTEGER, computed_at TEXT, PRIMARY KEY (offer_source, offer_id, mode));
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, source TEXT,
  pages_fetched INTEGER DEFAULT 0, offers_seen INTEGER DEFAULT 0,
  offers_new INTEGER DEFAULT 0, status TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS notifications (
  source TEXT, offer_id TEXT, channel TEXT, sent_at TEXT,
  PRIMARY KEY (source, offer_id, channel));
CREATE TABLE IF NOT EXISTS fetch_runs (source TEXT NOT NULL, started_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS analyses (
  source TEXT, offer_id TEXT, fingerprint TEXT, model TEXT, verdict TEXT, data TEXT,
  created_at TEXT, PRIMARY KEY (source, offer_id));
CREATE TABLE IF NOT EXISTS geocache (q TEXT PRIMARY KEY, lat REAL, lon REAL, postcode TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # --- offers -----------------------------------------------------------------
    def upsert_offers(self, offers: list[RawOffer]) -> list[RawOffer]:
        """Insert offers; return those never seen before. Updates last_seen for known ones."""
        new: list[RawOffer] = []
        t = now()
        for o in offers:
            cur = self.db.execute(
                "UPDATE offers SET last_seen_at=?, missed_runs=0, expired=0 "
                "WHERE source=? AND id=?",
                (t, o.source, o.id),
            )
            if cur.rowcount:
                continue
            self.db.execute(
                "INSERT INTO offers (source,id,url,title,company,contract_type,location_label,"
                "postcode,lat,lon,hours_label,weekly_hours,schedule_hints,salary_label,"
                "description,published_at,first_seen_at,last_seen_at,origin_url,contact) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    o.source,
                    o.id,
                    o.url,
                    o.title,
                    o.company,
                    o.contract_type,
                    o.location_label,
                    o.postcode,
                    o.lat,
                    o.lon,
                    o.hours_label,
                    o.weekly_hours,
                    json.dumps(o.schedule_hints),
                    o.salary_label,
                    o.description,
                    o.published_at,
                    t,
                    t,
                    o.origin_url,
                    o.contact,
                ),
            )
            new.append(o)
        self.db.commit()
        return new

    def mark_missed(self, source: str, seen_ids: set[str], threshold: int = 3) -> None:
        """Offers absent from this run's listing get missed_runs+1; >= threshold → expired."""
        rows = self.db.execute(
            "SELECT id FROM offers WHERE source=? AND expired=0", (source,)
        ).fetchall()
        for r in rows:
            if r["id"] not in seen_ids:
                self.db.execute(
                    "UPDATE offers SET missed_runs=missed_runs+1, "
                    "expired=(missed_runs+1>=?) WHERE source=? AND id=?",
                    (threshold, source, r["id"]),
                )
        self.db.commit()

    def data_version(self) -> str:
        """Changes whenever a run happened or offers were added; ignores hide/unhide."""
        run = self.db.execute("SELECT COALESCE(MAX(id), 0) FROM runs").fetchone()[0]
        n = self.db.execute("SELECT COUNT(*) FROM offers").fetchone()[0]
        return f"{run}:{n}"

    # --- politeness quota: how many times a source was actually fetched over the network ---
    def count_fetch_runs(self, source: str, hours: float = 24) -> int:
        cutoff = (datetime.now(UTC) - timedelta(hours=hours)).isoformat(timespec="seconds")
        return self.db.execute(
            "SELECT COUNT(*) FROM fetch_runs WHERE source=? AND started_at > ?", (source, cutoff)
        ).fetchone()[0]

    def record_fetch_run(self, source: str) -> None:
        self.db.execute("INSERT INTO fetch_runs VALUES (?, ?)", (source, now()))
        self.db.commit()

    def hours_since_last_ok_run(self) -> float | None:
        """Hours since the last successful run started (None if there never was one)."""
        r = self.db.execute(
            "SELECT started_at FROM runs WHERE status='ok' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not r:
            return None
        return (datetime.now(UTC) - datetime.fromisoformat(r["started_at"])).total_seconds() / 3600

    def analysis_fingerprint(self, source: str, oid: str) -> str | None:
        r = self.db.execute(
            "SELECT fingerprint FROM analyses WHERE source=? AND offer_id=?", (source, oid)
        ).fetchone()
        return r["fingerprint"] if r else None

    def save_analysis(self, source, oid, fp, model, verdict, data: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO analyses VALUES (?,?,?,?,?,?,?)",
            (source, oid, fp, model, verdict, data, now()),
        )
        self.db.commit()

    def analyses(self) -> dict[tuple[str, str], dict]:
        rows = self.db.execute("SELECT source, offer_id, data FROM analyses").fetchall()
        return {(r["source"], r["offer_id"]): json.loads(r["data"]) for r in rows}

    def known_ids(self, source: str) -> set[str]:
        rows = self.db.execute("SELECT id FROM offers WHERE source=?", (source,)).fetchall()
        return {r["id"] for r in rows}

    def all_offers(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM offers").fetchall()

    def set_hidden(self, source: str, oid: str, hidden: bool = True) -> None:
        self.db.execute(
            "UPDATE offers SET hidden=? WHERE source=? AND id=?", (int(hidden), source, oid)
        )
        self.db.commit()

    def set_location(self, source: str, oid: str, lat: float, lon: float, postcode: str | None):
        self.db.execute(
            "UPDATE offers SET lat=?, lon=?, postcode=? WHERE source=? AND id=?",
            (lat, lon, postcode, source, oid),
        )
        self.db.commit()

    # --- commutes ---------------------------------------------------------------
    def get_commute(self, source: str, oid: str, mode: str, max_age_days: int = 30):
        r = self.db.execute(
            "SELECT * FROM commutes WHERE offer_source=? AND offer_id=? AND mode=?",
            (source, oid, mode),
        ).fetchone()
        if r and datetime.fromisoformat(r["computed_at"]) > datetime.now(UTC) - timedelta(
            days=max_age_days
        ):
            return r
        return None

    def put_commute(self, source, oid, mode, minutes, transfers, estimate) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO commutes VALUES (?,?,?,?,?,?,?)",
            (source, oid, mode, minutes, transfers, int(estimate), now()),
        )
        self.db.commit()

    def commutes_by_offer(self, mode: str = "transit") -> dict[tuple[str, str], sqlite3.Row]:
        rows = self.db.execute("SELECT * FROM commutes WHERE mode=?", (mode,)).fetchall()
        return {(r["offer_source"], r["offer_id"]): r for r in rows}

    # --- geocache ---------------------------------------------------------------
    def geo_get(self, q: str):
        return self.db.execute("SELECT * FROM geocache WHERE q=?", (q,)).fetchone()

    def geo_put(self, q: str, lat: float, lon: float, postcode: str | None) -> None:
        self.db.execute("INSERT OR REPLACE INTO geocache VALUES (?,?,?,?)", (q, lat, lon, postcode))
        self.db.commit()

    # --- runs / notifications ---------------------------------------------------
    def start_run(self, source: str) -> int:
        cur = self.db.execute(
            "INSERT INTO runs (started_at, source, status) VALUES (?,?,'running')", (now(), source)
        )
        self.db.commit()
        return int(cur.lastrowid or 0)

    def finish_run(self, rid, status, pages=0, seen=0, new=0, error=None) -> None:
        self.db.execute(
            "UPDATE runs SET status=?, pages_fetched=?, offers_seen=?, offers_new=?, error=? "
            "WHERE id=?",
            (status, pages, seen, new, error, rid),
        )
        self.db.commit()

    def last_ok_seen(self, source: str) -> int:
        r = self.db.execute(
            "SELECT offers_seen FROM runs WHERE source=? AND status='ok' ORDER BY id DESC LIMIT 1",
            (source,),
        ).fetchone()
        return r["offers_seen"] if r else 0

    def last_run(self, source: str):
        return self.db.execute(
            "SELECT * FROM runs WHERE source=? ORDER BY id DESC LIMIT 1", (source,)
        ).fetchone()

    def recent_runs(self, n: int = 30):
        return self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,)).fetchall()

    def notified(self, channel: str) -> set[tuple[str, str]]:
        rows = self.db.execute(
            "SELECT source, offer_id FROM notifications WHERE channel=?", (channel,)
        ).fetchall()
        return {(r["source"], r["offer_id"]) for r in rows}

    def mark_notified(self, keys: list[tuple[str, str]], channel: str) -> None:
        self.db.executemany(
            "INSERT OR IGNORE INTO notifications VALUES (?,?,?,?)",
            [(s, i, channel, now()) for s, i in keys],
        )
        self.db.commit()
