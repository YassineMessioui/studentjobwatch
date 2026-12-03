# Writing a source adapter

A source adapter turns one search from `config.yaml` into a list of normalised offers. The core owns
everything about *how* the network is used; the adapter only knows *what* to read.

## The contract

An adapter is a Python module with a `create(options)` function that returns an object with a `name`
and a `fetch` method (see `jobwatch/sources/base.py`):

```python
# sources_local/my_source.py   (git-ignored: see "Where it lives")
from jobwatch.models import RawOffer, SourceQuery
from jobwatch.sources.polite import PoliteFetcher, RobotsDisallowed

NAME = "my_source"  # optional; defaults to the file name


class MySource:
    name = NAME

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    def fetch(
        self, query: SourceQuery, fetcher: PoliteFetcher, known_ids: set[str]
    ) -> list[RawOffer]:
        offers: list[RawOffer] = []
        for page in range(1, query.max_pages + 1):
            html = fetcher.get_listing_page(
                f"{self.base_url}/jobs", {"q": query.params.get("q"), "page": page}
            )
            rows = parse_listing(html)  # your parsing code
            if not rows:
                break
            for row in rows:
                if row["id"] in known_ids:  # fetch each offer's details once, when first seen
                    offers.append(stub(row))
                    continue
                try:
                    detail = fetcher.get_detail(row["url"])
                except RobotsDisallowed:
                    continue  # skipped and logged by the core
                offers.append(to_raw_offer(row, detail))
        return offers


def create(options: dict) -> MySource:
    return MySource(options["base_url"])
```

Select it from `config.yaml`:

```yaml
source_options:
  my_source: { base_url: "https://jobs.example.org" }
searches:
  - name: nearby
    source: my_source
    params: { q: "tutor" }
    contract_types: [CDD]
```

`RawOffer` fields (all in `jobwatch/models.py`): `id` (stable per source), `url`, `title`, `company`,
`contract_type`, `location_label`, optional `lat`/`lon`/`postcode`, `description`, `hours_label`,
`salary_label`, `published_at`. Use the helpers in `jobwatch/text.py` (`parse_weekly_hours`,
`detect_hints`, `extract_contact`) to fill `weekly_hours` and `schedule_hints` from free text.

## Rules the core enforces (you cannot opt out)

All network access goes through the `PoliteFetcher` you are handed. Do not create your own HTTP client.

- at least 3 s between requests to the same host
- at most 5 listing pages per query per run (`get_listing_page`), at most 100 detail pages per run (`get_detail`)
- at most 4 network runs per source in any 24 hours
- `robots.txt` is fetched first and obeyed; a disallowed URL raises `RobotsDisallowed` and is logged
- every request carries an honest `User-Agent` with your `contact_email`

Configuration can make these stricter, never looser. If a rule stops a search, the run records it as
`skipped` and carries on.

## Where it lives

Private adapters go in `sources_local/` (path set by `sources_dir` in `config.yaml`). The folder is
git-ignored and the pre-commit hook refuses to stage anything in it. Built-in adapters live in
`jobwatch/sources/`; `example_fixture.py` is the smallest complete example and needs no network.

A module that fails to import is logged and skipped; it never stops the app.

## Testing your adapter

Write hand-made fixtures (invented companies, addresses and contacts) and test the parsing against
them. Never commit pages or offers collected from a real site. The test suite runs with the network
disabled (`pytest-socket`), so a test cannot fetch anything even by mistake.

## Before you point it at a site

Read the site's terms of service and `robots.txt`. If the site does not want automated access, do not
write an adapter for it: JobWatch is for personal use at a polite pace, and it will refuse paths that
`robots.txt` disallows.
