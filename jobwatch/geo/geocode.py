"""Géoplateforme geocoder (BAN successor; free, no key). Verified response shape 2026-11-30."""

from __future__ import annotations

import logging
import re

import httpx

from jobwatch.store import Store

log = logging.getLogger(__name__)
URL = "https://data.geopf.fr/geocodage/search"
_LOC_RE = re.compile(r"^(.*?)\s*\((\d{2,3})\)\s*$")


def split_location(label: str) -> tuple[str, str | None]:
    """'VILLEBON SUR YVETTE (91)' -> ('VILLEBON SUR YVETTE', '91')."""
    m = _LOC_RE.match(label.strip())
    return (m.group(1), m.group(2)) if m else (label.strip(), None)


class Geocoder:
    def __init__(
        self, store: Store, client: httpx.Client | None = None, user_agent: str = ""
    ) -> None:
        self.store = store
        self.client = client or httpx.Client(
            timeout=15.0, headers={"User-Agent": user_agent or "JobWatch/0.1 (personal use)"}
        )

    def _query(self, q: str, municipality: bool, dept: str | None):
        params: dict[str, str | int] = {"q": q, "limit": 5}
        if municipality:
            params["type"] = "municipality"
        r = self.client.get(URL, params=params)
        r.raise_for_status()
        feats = r.json().get("features", [])
        if dept:
            feats = [f for f in feats if str(f["properties"].get("depcode", "")) == dept] or feats
        return feats[0] if feats else None

    def geocode(self, q: str, municipality: bool = False, dept: str | None = None):
        """Return (lat, lon, postcode) or None. Cached by input string."""
        key = f"{'m' if municipality else 'a'}|{dept or ''}|{q}"
        hit = self.store.geo_get(key)
        if hit:
            return hit["lat"], hit["lon"], hit["postcode"]
        try:
            f = self._query(q, municipality, dept)
        except (httpx.HTTPError, ValueError) as e:
            log.warning("geocode failed for %r: %s", q, e)
            return None
        if not f:
            return None
        lon, lat = f["geometry"]["coordinates"]
        pc = f["properties"].get("postcode")
        self.store.geo_put(key, lat, lon, pc)
        return lat, lon, pc

    def geocode_offer_location(self, label: str):
        name, dept = split_location(label)
        return self.geocode(name, municipality=True, dept=dept)
