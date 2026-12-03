# Changelog

## 0.1.0

First public release.

- Pluggable sources: a registry that discovers built-in adapters and private ones from a git-ignored
  folder; an example adapter that runs on hand-written fixtures with no network.
- `PoliteFetcher` enforced in the core: 3 s minimum delay per host, at most 5 listing pages per query,
  at most 4 network runs per source per day, `robots.txt` obeyed, honest User-Agent with a contact address.
- SQLite store with dedupe by `(source, id)` and expiry after three missed runs.
- YAML filters, re-evaluated on every read; keyword bonus; hours and commute limits.
- Commute-time ranking: transit API when configured, straight-line estimate otherwise (labelled).
- Availability scoring with a plain-language explanation for every score.
- E-mail digest (HTML + plain text, light/dark safe), web UI, scheduler with catch-up, optional launchd setup.
- Optional AI read of job descriptions against a profile, with validated, evidence-checked output.
- Docker image and compose file; demo mode works with no keys and no network.
