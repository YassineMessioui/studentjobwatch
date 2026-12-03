"""The Source protocol: what an adapter must implement.

An adapter turns one search (`SourceQuery`) into normalised `RawOffer`s. It never creates its own
HTTP client: all network access goes through the `PoliteFetcher` the core hands to `fetch`, which
enforces the hard politeness limits (delays, page caps, robots.txt, daily quota).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from jobwatch.models import RawOffer, SourceQuery

if TYPE_CHECKING:
    from jobwatch.sources.polite import PoliteFetcher


class SourceError(Exception):
    """The source failed in a way worth reporting (bad page structure, unexpected data...)."""


class Source(Protocol):
    name: str

    def fetch(
        self, query: SourceQuery, fetcher: PoliteFetcher, known_ids: set[str]
    ) -> list[RawOffer]:
        """Return the current offers for `query`.

        `known_ids` are ids already stored: for those, an adapter may return an id-only stub and
        skip fetching details (fetch each offer's detail page once, when first seen).
        """
        ...
