from datetime import datetime

import httpx

from jobwatch.geo.geocode import Geocoder, split_location
from jobwatch.geo.router import (
    Commute,
    FallbackRouter,
    HaversineRouter,
    PrimRouter,
    haversine_km,
)
from jobwatch.store import Store

PARIS, LYON = (48.8566, 2.3522), (45.7640, 4.8357)
WHEN = datetime(2026, 1, 5, 17, 30)


def test_haversine_distance_is_about_right():
    assert 390 < haversine_km(PARIS, LYON) < 400
    assert haversine_km(PARIS, PARIS) == 0


def test_straight_line_fallback_is_flagged_as_an_estimate():
    c = HaversineRouter().travel_minutes(PARIS, (48.8800, 2.3600), "transit", WHEN)
    assert c is not None and c.estimate is True and c.transfers is None
    assert 10 < c.minutes < 40
    far = HaversineRouter().travel_minutes(PARIS, LYON, "transit", WHEN)
    assert far.minutes > c.minutes * 10  # monotone in distance


class Down:
    def travel_minutes(self, *a):
        return None


class Up:
    def travel_minutes(self, *a):
        return Commute(23.0, 1, False)


def test_fallback_router_prefers_real_routing_but_never_returns_nothing():
    assert (
        FallbackRouter(Up(), HaversineRouter()).travel_minutes(PARIS, LYON, "t", WHEN).minutes
        == 23.0
    )
    est = FallbackRouter(Down(), HaversineRouter()).travel_minutes(PARIS, LYON, "t", WHEN)
    assert est.estimate is True  # transit API failed -> estimate
    assert (
        FallbackRouter(None, HaversineRouter()).travel_minutes(PARIS, LYON, "t", WHEN).estimate
        is True
    )


def test_transit_router_parses_duration_and_survives_errors():
    def ok(req):
        assert "apikey" in req.headers and req.url.params["from"] == "2.3522;48.8566"
        return httpx.Response(200, json={"journeys": [{"duration": 1500, "nb_transfers": 2}]})

    r = PrimRouter(
        "KEY", "https://api.test/v2", client=httpx.Client(transport=httpx.MockTransport(ok))
    )
    c = r.travel_minutes(PARIS, (48.88, 2.36), "transit", WHEN)
    assert c == Commute(25.0, 2, False)
    bad = PrimRouter(
        "KEY",
        "https://api.test/v2",
        client=httpx.Client(transport=httpx.MockTransport(lambda q: httpx.Response(500))),
    )
    assert bad.travel_minutes(PARIS, LYON, "transit", WHEN) is None


def test_geocoder_caches_by_input_string():
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(
            200,
            json={
                "features": [
                    {
                        "geometry": {"coordinates": [2.35, 48.85]},
                        "properties": {"postcode": "75004", "depcode": "75"},
                    }
                ]
            },
        )

    g = Geocoder(Store(":memory:"), client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert g.geocode("1 Rue Exemple, 75000 Paris") == (48.85, 2.35, "75004")
    assert g.geocode("1 Rue Exemple, 75000 Paris") == (48.85, 2.35, "75004")
    assert len(calls) == 1  # second call served from the cache


def test_geocoder_failure_is_not_fatal():
    g = Geocoder(
        Store(":memory:"),
        client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
    )
    assert g.geocode("anywhere") is None


def test_split_location():
    assert split_location("VILLE EXEMPLE (91)") == ("VILLE EXEMPLE", "91")
    assert split_location("Paris") == ("Paris", None)
