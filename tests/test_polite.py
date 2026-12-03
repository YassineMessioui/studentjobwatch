"""The politeness limits are hard: configuration can only tighten them."""

import httpx
import pytest

from jobwatch.sources import polite
from jobwatch.sources.polite import (
    MAX_DETAIL_REQUESTS_PER_RUN,
    MAX_FETCH_RUNS_PER_DAY,
    MAX_PAGES_PER_QUERY,
    MIN_DELAY_SECONDS,
    ContactRequired,
    PageLimitExceeded,
    PoliteFetcher,
    RobotsDisallowed,
    RunQuotaExceeded,
    StoreQuota,
    build_user_agent,
)
from jobwatch.store import Store

CONTACT = "me@mail.test"


class Clock:
    """Fake time: sleep() advances it, so tests are instant and exact."""

    def __init__(self):
        self.t = 1000.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


def make(robots="User-agent: *\nDisallow: /private/\n", status=200, handler=None, **kw):
    seen: list[httpx.Request] = []
    clock = Clock()

    def default(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/robots.txt":
            return httpx.Response(status, text=robots)
        return httpx.Response(200, text=f"ok {req.url.path}")

    client = httpx.Client(transport=httpx.MockTransport(handler or default))
    if handler:
        orig = handler

        def wrapped(req):
            seen.append(req)
            if req.url.path == "/robots.txt":
                return httpx.Response(status, text=robots)
            return orig(req)

        client = httpx.Client(transport=httpx.MockTransport(wrapped))
    f = PoliteFetcher("src", CONTACT, client=client, sleep=clock.sleep, clock=clock.now, **kw)
    return f, seen, clock


def test_user_agent_needs_a_real_contact():
    assert "me@mail.test" in build_user_agent(CONTACT) and build_user_agent(CONTACT).startswith(
        "JobWatch/"
    )
    for bad in ("", "no-at-sign", "you@example.com", "x@example.org"):
        with pytest.raises(ContactRequired):
            build_user_agent(bad)
    f = PoliteFetcher(
        "src", "", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    )
    with pytest.raises(ContactRequired):  # nothing is sent without a contact
        f.get_listing_page("https://site.test/list")


def test_limits_are_clamped_when_config_asks_for_more():
    f, _, _ = make(min_delay=0.0, max_pages=999, max_details=10_000, retries=50)
    assert f.min_delay == MIN_DELAY_SECONDS == 3.0
    assert f.max_pages == MAX_PAGES_PER_QUERY == 5
    assert f.max_details == MAX_DETAIL_REQUESTS_PER_RUN
    assert f.retries <= 3
    tighter, _, _ = make(min_delay=10, max_pages=2)
    assert tighter.min_delay == 10 and tighter.max_pages == 2  # stricter config is honoured


def test_min_three_seconds_between_requests_to_the_same_host():
    f, seen, clock = make(min_delay=0.0)  # config asks for no delay
    f.start_query()
    f.get_listing_page("https://site.test/a")
    f.get_listing_page("https://site.test/b")
    f.get_listing_page("https://site.test/c")
    times = [round(s, 1) for s in clock.sleeps]
    assert all(s >= 2.9 for s in times) and len(times) >= 3
    # robots.txt, a, b, c: every consecutive pair of requests is >= 3 s apart on the clock
    assert [r.url.path for r in seen] == ["/robots.txt", "/a", "/b", "/c"]


def test_other_hosts_do_not_wait_for_each_other():
    f, _, clock = make()
    f.get_listing_page("https://one.test/x")  # robots.txt, then a 3 s pause, then the page
    n = len(clock.sleeps)
    f.get_listing_page("https://two.test/x")
    # the new host owes exactly one pause (between its own robots.txt and its page), nothing more
    assert len(clock.sleeps) - n == 1 and clock.sleeps[-1] == 3.0


def test_never_more_than_five_listing_pages_per_query():
    f, seen, _ = make(max_pages=50)  # config asks for 50
    f.start_query()
    for i in range(5):
        f.get_listing_page(f"https://site.test/p{i}")
    with pytest.raises(PageLimitExceeded):
        f.get_listing_page("https://site.test/p5")
    assert len([r for r in seen if r.url.path.startswith("/p")]) == 5  # the 6th never went out
    f.start_query()  # a new query gets a fresh budget
    f.get_listing_page("https://site.test/again")


def test_detail_pages_are_capped_per_run():
    f, _, _ = make(max_details=3)
    for i in range(3):
        f.get_detail(f"https://site.test/offer/{i}")
    with pytest.raises(PageLimitExceeded):
        f.get_detail("https://site.test/offer/3")


def test_robots_txt_is_fetched_first_and_obeyed():
    f, seen, _ = make()
    assert f.get_listing_page("https://site.test/public") == "ok /public"
    assert seen[0].url.path == "/robots.txt"
    with pytest.raises(RobotsDisallowed):
        f.get_detail("https://site.test/private/offer/1")
    assert not any(r.url.path.startswith("/private") for r in seen)  # never requested


def test_robots_rules_for_a_different_agent_are_not_ours_but_star_is():
    f, _, _ = make(robots="User-agent: jobwatch\nDisallow: /\n")
    with pytest.raises(RobotsDisallowed):
        f.get_listing_page("https://site.test/anything")


def test_robots_unreachable_or_5xx_means_do_not_fetch_but_404_means_allowed():
    f, seen, _ = make(status=503, robots="down")
    with pytest.raises(RobotsDisallowed):
        f.get_listing_page("https://site.test/x")
    assert [r.url.path for r in seen] == ["/robots.txt"]
    ok, _, _ = make(status=404, robots="")
    assert ok.get_listing_page("https://site.test/x") == "ok /x"


def test_redirect_to_a_disallowed_path_is_not_followed():
    def handler(req):
        if req.url.path == "/start":
            return httpx.Response(302, headers={"location": "/private/secret"})
        return httpx.Response(200, text="should not be reached")

    f, seen, _ = make(handler=handler)
    with pytest.raises(RobotsDisallowed):
        f.get_listing_page("https://site.test/start")
    assert not any(r.url.path == "/private/secret" for r in seen)


def test_honest_user_agent_with_contact_is_sent():
    f, seen, _ = make()
    f.get_listing_page("https://site.test/x")
    assert all("me@mail.test" in r.headers["user-agent"] for r in seen)
    assert all(r.headers["user-agent"].startswith("JobWatch/") for r in seen)


def test_retries_transient_errors_with_backoff_then_gives_up():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(503) if calls["n"] < 3 else httpx.Response(200, text="finally")

    f, _, clock = make(handler=handler)
    assert f.get_listing_page("https://site.test/flaky") == "finally"
    assert max(clock.sleeps) >= 6  # backed off, not hammered
    dead, _, _ = make(handler=lambda r: httpx.Response(500), retries=1)
    with pytest.raises(httpx.HTTPError):
        dead.get_listing_page("https://site.test/dead")


def test_daily_run_quota_holds_even_if_config_asks_for_more():
    store = Store(":memory:")
    q = StoreQuota(store, max_runs=100)  # config asks for 100/day
    assert q.max_runs == MAX_FETCH_RUNS_PER_DAY == 4
    for _ in range(4):
        q.begin("site")
    with pytest.raises(RunQuotaExceeded):
        q.begin("site")
    q.begin("another-source")  # quota is per source


def test_quota_is_charged_on_the_first_request_and_blocks_before_sending():
    store = Store(":memory:")

    def fetcher():
        c = Clock()
        client = httpx.Client(
            transport=httpx.MockTransport(lambda r: httpx.Response(200, text="x"))
        )
        return PoliteFetcher(
            "site", CONTACT, quota=StoreQuota(store), client=client, sleep=c.sleep, clock=c.now
        )

    for _ in range(4):
        fetcher().get_listing_page("https://site.test/x")  # four runs fine
    sent: list = []
    f = PoliteFetcher(
        "site",
        CONTACT,
        quota=StoreQuota(store),
        client=httpx.Client(
            transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200))
        ),
    )
    with pytest.raises(RunQuotaExceeded):
        f.get_listing_page("https://site.test/x")
    assert sent == []  # not even robots.txt was requested
    assert store.count_fetch_runs("site", 24) == 4


def test_module_constants_are_the_documented_limits():
    assert (
        polite.MIN_DELAY_SECONDS,
        polite.MAX_PAGES_PER_QUERY,
        polite.MAX_FETCH_RUNS_PER_DAY,
    ) == (3.0, 5, 4)
