"""PoliteFetcher: the only way a source adapter may touch the network.

The limits below are hard-coded on purpose. Configuration can make a source *more* polite, never
less: every value passed in is clamped to these bounds, and adapters never see the raw HTTP client.

  * at least MIN_DELAY_SECONDS between requests to the same host
  * at most MAX_PAGES_PER_QUERY listing pages per query per run
  * at most MAX_DETAIL_REQUESTS_PER_RUN detail pages per run
  * at most MAX_FETCH_RUNS_PER_DAY runs per source in any 24 hours
  * robots.txt is fetched first and obeyed; a disallowed URL is skipped (and logged)
  * an honest User-Agent that carries a real contact e-mail address
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from typing import Protocol
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import httpx

from jobwatch import __version__

log = logging.getLogger(__name__)

MIN_DELAY_SECONDS = 3.0
MAX_PAGES_PER_QUERY = 5
MAX_DETAIL_REQUESTS_PER_RUN = 100
MAX_FETCH_RUNS_PER_DAY = 4
MAX_REDIRECTS = 3


class PolitenessError(Exception):
    """A politeness rule stopped a request. Raised before anything is sent."""


class RobotsDisallowed(PolitenessError):
    pass


class PageLimitExceeded(PolitenessError):
    pass


class RunQuotaExceeded(PolitenessError):
    pass


class ContactRequired(PolitenessError):
    pass


class NetworkUnavailable(Exception):
    """No internet when the first request was about to be sent (after the retry window)."""


class RunQuota(Protocol):
    def begin(self, source: str) -> None:
        """Record a network run for `source`, or raise RunQuotaExceeded."""


class StoreQuota:
    """Quota backed by the SQLite store (survives restarts, counts manual runs too)."""

    def __init__(self, store, max_runs: int = MAX_FETCH_RUNS_PER_DAY) -> None:
        self.store = store
        self.max_runs = min(max_runs, MAX_FETCH_RUNS_PER_DAY)

    def begin(self, source: str) -> None:
        n = self.store.count_fetch_runs(source, 24)
        if n >= self.max_runs:
            raise RunQuotaExceeded(
                f"{source}: already fetched {n} times in the last 24 h (limit {self.max_runs})"
            )
        self.store.record_fetch_run(source)


def build_user_agent(contact_email: str) -> str:
    """'JobWatch/0.1 (personal use; contact: you@host)'. Refuses missing or placeholder contacts."""
    email = (contact_email or "").strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or email.lower().endswith(
        ("@example.com", "@example.org", "@example.net")
    ):
        raise ContactRequired(
            "set a real contact e-mail (contact_email in config.yaml) before fetching any site: "
            "it goes in the User-Agent so site owners can reach you"
        )
    return f"JobWatch/{__version__} (personal use; contact: {email})"


class PoliteFetcher:
    def __init__(
        self,
        source_name: str,
        contact_email: str,
        quota: RunQuota | None = None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        min_delay: float = MIN_DELAY_SECONDS,
        max_pages: int = MAX_PAGES_PER_QUERY,
        max_details: int = MAX_DETAIL_REQUESTS_PER_RUN,
        retries: int = 2,
        online: Callable[[], bool] | None = None,
    ) -> None:
        self.source_name = source_name
        self._online = online  # checked (with retries) before the first real request of a run
        self._offline = False
        self._contact = contact_email
        self._quota = quota
        self._client = client
        self._sleep, self._clock = sleep, clock
        # clamp: configuration may only tighten the limits
        self.min_delay = max(float(min_delay), MIN_DELAY_SECONDS)
        self.max_pages = max(1, min(int(max_pages), MAX_PAGES_PER_QUERY))
        self.max_details = max(1, min(int(max_details), MAX_DETAIL_REQUESTS_PER_RUN))
        self.retries = max(0, min(int(retries), 3))
        self._last: dict[str, float] = {}
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}
        self._pages = 0
        self._details = 0
        self._began = False
        self._ua: str | None = None

    # -- public API for adapters ------------------------------------------------------------
    def start_query(self) -> None:
        """Called by the core before each query: resets the per-query page counter."""
        self._pages = 0

    def get_listing_page(self, url: str, params: dict | None = None) -> str:
        if self._pages >= self.max_pages:
            raise PageLimitExceeded(f"at most {self.max_pages} listing pages per query per run")
        self._pages += 1
        return self._get(url, params)

    def get_detail(self, url: str) -> str:
        if self._details >= self.max_details:
            raise PageLimitExceeded(f"at most {self.max_details} detail pages per run")
        self._details += 1
        return self._get(url, None)

    def allowed(self, url: str) -> bool:
        parser = self._robots_for(url)
        return parser is not None and parser.can_fetch(self.user_agent, url)

    @property
    def user_agent(self) -> str:
        if self._ua is None:
            self._ua = build_user_agent(self._contact)  # raises ContactRequired
        return self._ua

    # -- internals --------------------------------------------------------------------------
    @property
    def client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=20.0, follow_redirects=False)
        return self._client

    def _host(self, url: str) -> str:
        p = urlparse(url)
        return f"{p.scheme}://{p.netloc}"

    def _wait(self, host: str) -> None:
        last = self._last.get(host)
        if last is not None:
            gap = self.min_delay - (self._clock() - last)
            if gap > 0:
                self._sleep(gap)
        self._last[host] = self._clock()

    def _begin_run(self) -> None:
        if self._offline:
            raise NetworkUnavailable("No internet connection (retried for about 10 minutes)")
        if not self._began:
            if self._online is not None and not self._online():
                self._offline = True
                raise NetworkUnavailable("No internet connection (retried for about 10 minutes)")
            if self._quota is not None:
                self._quota.begin(self.source_name)
            self._began = True

    def _robots_for(self, url: str) -> robotparser.RobotFileParser | None:
        host = self._host(url)
        if host in self._robots:
            return self._robots[host]
        _ = self.user_agent  # validates the contact before the very first request
        self._begin_run()
        self._wait(host)
        parser: robotparser.RobotFileParser | None
        try:
            r = self.client.get(f"{host}/robots.txt", headers={"User-Agent": self.user_agent})
        except httpx.HTTPError as e:
            log.warning("robots.txt unreachable for %s (%s): not fetching", host, e)
            parser = None
        else:
            if r.status_code == 200:
                parser = robotparser.RobotFileParser()
                parser.parse(r.text.splitlines())
            elif 400 <= r.status_code < 500:
                parser = robotparser.RobotFileParser()
                parser.parse([])  # no robots.txt: everything allowed (RFC 9309)
            else:
                log.warning("robots.txt on %s returned %s: not fetching", host, r.status_code)
                parser = None
        self._robots[host] = parser
        return parser

    def _get(self, url: str, params: dict | None) -> str:
        _ = self.user_agent
        err: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                return self._request(url, params)
            except PolitenessError:
                raise
            except httpx.HTTPError as e:
                err = e
                if attempt < self.retries:
                    self._sleep(self.min_delay * (2**attempt) * 2)
        raise httpx.HTTPError(f"GET {url} failed after retries: {err!r}")

    def _request(self, url: str, params: dict | None) -> str:
        for _hop in range(MAX_REDIRECTS + 1):
            if not self.allowed(url):
                log.warning("robots.txt disallows %s: skipped", url)
                raise RobotsDisallowed(f"robots.txt disallows {url}")
            host = self._host(url)
            self._wait(host)
            r = self.client.get(url, params=params, headers={"User-Agent": self.user_agent})
            if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                url, params = urljoin(url, r.headers["location"]), None  # re-checked above
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                raise httpx.HTTPStatusError("retryable", request=r.request, response=r)
            r.raise_for_status()
            return r.text
        raise httpx.TooManyRedirects(f"too many redirects for {url}")
