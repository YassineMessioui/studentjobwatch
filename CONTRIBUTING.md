# Contributing

Thanks for looking. JobWatch is small on purpose; the bar is: tested, typed, polite.

## Dev setup

```bash
git clone https://github.com/YassineMessioui/studentjobwatch && cd studentjobwatch
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pre-commit install
```

Run everything CI runs:

```bash
ruff check . && ruff format --check . && mypy jobwatch && pytest --cov=jobwatch
```

## Rules

- **No real data in git, ever.** Fixtures are hand-written fake offers (invented companies, addresses,
  contacts). Do not commit pages, listings or offers collected from any real site, and do not commit
  `config.yaml`, `.env`, `profile.yaml`, SQLite files, or anything under `sources_local/` or `data/`.
  The pre-commit hook and CI both refuse these.
- **Tests never use the network.** `pytest-socket` blocks it; use fixtures and `httpx.MockTransport`.
- **Politeness stays in the core.** Adapters must fetch through `PoliteFetcher`. Changes that loosen the
  limits (delay, page caps, daily quota, robots.txt) will not be merged; tightening is welcome.
- Type hints on public functions; ruff-formatted.
- Conventional commits: `feat:`, `fix:`, `docs:`, `test:`, `chore:`.

## Adding a source

See [docs/writing-a-source.md](docs/writing-a-source.md). Site-specific adapters are not accepted into
this repository: keep yours in `sources_local/`.
