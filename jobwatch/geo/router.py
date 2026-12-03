from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

import httpx

log = logging.getLogger(__name__)
LatLon = tuple[float, float]


@dataclass(slots=True)
class Commute:
    minutes: float
    transfers: int | None
    estimate: bool


class Router(Protocol):
    def travel_minutes(
        self, origin: LatLon, dest: LatLon, mode: str, depart_at: datetime
    ) -> Commute | None: ...


def haversine_km(a: LatLon, b: LatLon) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = (
        math.sin((la2 - la1) / 2) ** 2
        + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    )
    return 6371.0 * 2 * math.asin(math.sqrt(h))


class HaversineRouter:
    """Straight-line fallback: distance x detour factor at an average transit speed."""

    def __init__(self, detour: float = 1.4, kmh: float = 20.0, overhead_min: float = 10.0):
        self.detour, self.kmh, self.overhead = detour, kmh, overhead_min

    def travel_minutes(self, origin, dest, mode, depart_at) -> Commute:
        km = haversine_km(origin, dest) * self.detour
        return Commute(round(km / self.kmh * 60 + self.overhead, 1), None, True)


class PrimRouter:
    """IDFM PRIM Navitia journeys. NOTE: base URL / auth style are configurable because the
    current PRIM docs could not be fetched during implementation — verify before relying on it."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        auth_style: str = "apikey-header",
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = client or httpx.Client(timeout=20.0)
        self.headers = (
            {"Authorization": f"apikey {api_key}"}
            if auth_style == "authorization"
            else {"apikey": api_key}
        )

    def travel_minutes(self, origin, dest, mode, depart_at) -> Commute | None:
        params = {
            "from": f"{origin[1]};{origin[0]}",
            "to": f"{dest[1]};{dest[0]}",
            "datetime": depart_at.strftime("%Y%m%dT%H%M%S"),
            "datetime_represents": "departure",
            "count": 1,
        }
        try:
            r = self.client.get(f"{self.base_url}/journeys", params=params, headers=self.headers)
            r.raise_for_status()
            j = r.json()["journeys"][0]
            return Commute(round(j["duration"] / 60, 1), j.get("nb_transfers"), False)
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            log.warning("PRIM routing failed: %s", e)
            return None


class FallbackRouter:
    def __init__(self, primary: Router | None, fallback: Router) -> None:
        self.primary, self.fallback = primary, fallback

    def travel_minutes(self, origin, dest, mode, depart_at) -> Commute | None:
        if self.primary:
            c = self.primary.travel_minutes(origin, dest, mode, depart_at)
            if c:
                return c
        return self.fallback.travel_minutes(origin, dest, mode, depart_at)
