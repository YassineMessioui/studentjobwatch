# JobWatch

A minimal, self-hosted job watcher with pluggable sources, commute-time ranking and availability scoring. Single-user, Python, SQLite, Docker.

I built JobWatch for myself first, to find a student job. I was checking several job sites by hand and thought I would automate it. It turned into a small, deliberately minimal codebase for students looking for student jobs across different websites. The sites I wanted to watch were French ones, so the defaults lean that way (French-language hints in the text parsing, a French address service for geocoding); the sources are pluggable, so the same core can watch any site you are allowed to.

[![CI](https://github.com/YassineMessioui/studentjobwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/YassineMessioui/studentjobwatch/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![The ranked offers page, running on the built-in fake demo offers](docs/img/demo.png)

*The ranked page on the bundled fixtures (invented offers): strong, medium and low matches, and short, medium and long commutes. Every number has an explanation under Details.*

## Features

- **Pluggable sources.** A small `Source` protocol and a registry that loads built-in adapters and private ones from a git-ignored folder. One example adapter ships; it reads hand-written fixtures and needs no network.
- **Dedupe and expiry.** Offers are keyed by `(source, id)`; one that disappears from the listings for three runs is marked expired and hidden, not deleted.
- **Filters in YAML.** Keywords (accent-insensitive), contract types, max weekly hours, max commute. Everything is stored; filters decide what you see, so changing them re-evaluates old offers.
- **Commute-time ranking.** Transit routing through an optional API, with a straight-line fallback that is always labelled as an estimate.
- **Availability scoring with explanations.** Your free slots against the offer's hours and schedule hints, with a plain-language reason for every score.
- **E-mail digest.** One card per offer, plain-text alternative, readable in light and dark mode.
- **Web UI.** Ranked list, sorting, search, hide/undo, run history; updates in place after a run, and it remembers your filters between visits.
- **Optional AI read.** A model summarises each description against your profile and lists its requirements; its output is validated and every blocker must quote the posting.
- **Docker.** `docker compose up` runs the whole demo with no keys and no network.

## Quickstart

```bash
cp .env.example .env
cp config.example.yaml config.yaml
docker compose up
```

Open <http://127.0.0.1:8000>. The default config uses the fixture source, so the page fills with fake offers right away. Without Docker:

```bash
pip install -e .
cp .env.example .env && cp config.example.yaml config.yaml
jobwatch run        # one fetch + score + notify cycle
jobwatch serve      # web UI on http://127.0.0.1:8000  (add --with-scheduler for timed runs)
```

Other commands: `jobwatch preview-email` (render the digest to `data/preview.html` without sending), `jobwatch test-email`, `jobwatch geocode "<address>"`, `jobwatch pause` / `resume`, `jobwatch launchd install` (macOS scheduling).

## Architecture

```mermaid
flowchart LR
    T[Scheduler / CLI / Run now] --> P[Pipeline]
    P --> R[Source registry]
    R --> A["Adapters<br/>built-in + sources_local/"]
    A -- "only through" --> F["PoliteFetcher<br/>robots.txt, delays, page caps, daily quota"]
    A --> S[(SQLite store)]
    S --> SC["Filters + scoring"]
    G["Geocoder + Router<br/>transit API / straight-line"] --> SC
    S -. optional .-> L[AI read of descriptions]
    L --> SC
    SC --> N[E-mail digest]
    SC --> W[Web UI]
```

| Module | Role |
|---|---|
| `sources/` | `Source` protocol, registry, `PoliteFetcher`, example adapter |
| `pipeline.py` | One run: fetch, store, geocode and route, score, notify; cross-process run lock |
| `store.py` | SQLite schema, dedupe, expiry, caches, run history |
| `filters.py`, `scoring.py` | Read-time filtering; availability and commute scores with reasons |
| `geo/` | Geocoding cache, `Router` interface, transit and straight-line routers |
| `notify/` | Digest rendering (Jinja2 templates) and SMTP delivery |
| `web/` | FastAPI app and server-rendered pages |
| `scheduler.py`, `launchd.py`, `net.py` | Timed runs, catch-up after sleep, offline retry |
| `llm/` | Optional, validated AI analysis |

## Design decisions

**SQLite.** One user, one process, a few thousand rows: a single file is the right size. It makes backup a file copy, needs no server in the Docker setup, and the store stays small enough to read in one sitting. A cross-process file lock keeps the scheduler, the CLI and the web "Run now" button from running at the same time.

**Dedupe and expiry.** An offer is new if `(source, id)` has not been seen. Notifications are recorded per channel, so an offer is never announced twice. Offers missing from three consecutive runs are marked expired rather than deleted, so a listing that briefly drops out does not lose its history, and a run that suddenly parses zero offers sends an alert instead of silently expiring everything.

**Routing interface and fallback.** Commute time sits behind `Router.travel_minutes(origin, dest, mode, depart_at)`. The default chain tries a real transit planner and falls back to straight-line distance with a detour factor. The fallback is always flagged as an estimate in the UI and in e-mails, so a rough number is never mistaken for a real one. Results are cached per destination.

**Politeness lives in the core.** Adapters never see an HTTP client; they get a `PoliteFetcher`. Its limits (3 s per host, 5 listing pages per query, 4 network runs per source per day, `robots.txt` obeyed, a User-Agent carrying a real contact address) are constants that configuration can tighten but never loosen, and tests prove they hold when config asks for more. Putting them in the core means a new adapter cannot forget them, and the guarantees are the same for every source.

**Availability scoring is a heuristic, on purpose.** Offer data is fuzzy: hours are often missing and schedules are free text. The score multiplies an hours fit by a slot fit from keywords, and every score carries a sentence saying why ("8 h/week; weekends match your Saturday slot"). A heuristic you can read and argue with beats an opaque number you have to trust.

## Writing your own source

See [docs/writing-a-source.md](docs/writing-a-source.md). Private adapters live in `sources_local/`, which is git-ignored.

## Responsible use

JobWatch is for **personal use**: one person watching job listings at a polite pace.

- Respect each site's terms of service and `robots.txt`. If a site does not want automated access, do not use this tool on it. JobWatch refuses paths that `robots.txt` disallows, and that is not configurable.
- The rate limits are built in on purpose and cannot be raised from configuration. Do not patch them out.
- Do not redistribute data you collect. Job listings and the contact details in them belong to their authors.
- This repository ships no adapter for any real site, and nothing collected from one. Anything you write for a specific site is your responsibility.
- The software is provided as is (see the MIT license), without warranty of any kind.

## Roadmap

- WhatsApp and Telegram notifiers (the `Notifier` interface is already separate)
- Hours-budget tracker for capped work permits
- Map view of offers
- Application tracking (applied, interview, rejected)

## License

[MIT](LICENSE)
