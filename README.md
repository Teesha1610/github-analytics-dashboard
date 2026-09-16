# GitHub Analytics Dashboard

![CI](https://github.com/Teesha1610/github-analytics-dashboard/actions/workflows/ci.yml/badge.svg)

A developer tool that queries the GitHub REST API, aggregates repository
metrics, and renders contribution and delivery trends. Python service, browser
dashboard, and a zero-dependency Node CLI over the same endpoints.

Runs against any public repository. A token is optional and only raises the
rate limit.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# See it immediately with synthetic data, no token needed
DEMO_MODE=true python -m server.app        # http://127.0.0.1:8090

# Real data
export GITHUB_TOKEN=ghp_yourtokenhere
python -m server.app
```

Terminal instead of browser:

```bash
node cli/gh-metrics.js repo fastapi/fastapi
node cli/gh-metrics.js owner vercel --limit 50
node cli/gh-metrics.js repo torvalds/linux --json > linux.json
```

The CLI needs Node 18 or newer and installs nothing. It uses the built-in
`fetch` and reads from the Python service, so both surfaces show identical
numbers.

## What it measures

| Metric | How it is derived |
| --- | --- |
| Commit activity | 52 weekly totals, 4-week trend against the prior 4 weeks, count of silent weeks |
| Bus factor | How few contributors account for half of all commits |
| Contribution share | Per-author commits, additions, deletions, active weeks |
| PR cycle time | Median and p90 hours from open to merge, merge rate, count open past 30 days |
| Issue responsiveness | Median hours from open to close, label distribution |
| Work rhythm | 7x24 punch card, peak hour, weekend and after-hours percentage |
| Code churn | Weekly additions against deletions, net lines, churn ratio |
| Owner rollup | Active against archived repos, total stars, dormant repos past 180 days |

Bus factor and the stale-PR count are the two worth reading first. A bus factor
of 1 on a dependency is a supply chain observation, not a trivia item.

## Layout

```
server/
  config.py         settings, all env-overridable
  github_client.py  REST client: pagination, ETag revalidation, 202 polling, backoff
  cache.py          TTL disk cache keyed by request signature
  metrics.py        pure aggregation functions, no network
  demo.py           synthetic GitHub for offline demos
  app.py            FastAPI endpoints, serves the dashboard
web/index.html      dashboard, hand-rolled SVG charts, no build step and no CDN
cli/gh-metrics.js   Node CLI, zero dependencies
tests/              29 tests, run without network access
```

## Three things that make the API harder than it looks

**The `/stats/` endpoints answer 202.** On a first request GitHub queues the
computation and returns an empty body. The client polls a bounded number of
times, then returns `None` so the UI can show a placeholder instead of a broken
chart.

**Quota is the scarce resource.** 60 requests an hour unauthenticated, 5,000
with a token. Responses are cached to disk with their ETag, so a stale entry
is revalidated with a conditional request, and a 304 costs nothing against the
limit. Pagination is capped by `MAX_PAGES` so one query cannot drain an hour's
budget.

**Secondary rate limits are separate.** They surface as 403 with `Retry-After`
and are not the same as primary exhaustion. The client honors the header,
backs off exponentially on 5xx, and distinguishes the two in its error
messages.

## HTTP API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/config` | whether a token is set, cache size, quota ceiling |
| GET | `/api/repo/{owner}/{name}` | full analytics for one repository |
| GET | `/api/repo/{owner}/{name}?include_prs=false` | skip the PR and issue calls |
| GET | `/api/owner/{owner}` | rollup across an org or user's repositories |
| GET | `/api/rate-limit` | live quota plus this process's request counters |
| DELETE | `/api/cache` | drop cached responses |

```bash
curl localhost:8090/api/repo/fastapi/fastapi | jq '.contributors.bus_factor'
```

## Configuration

| Variable | Default | Notes |
| --- | --- | --- |
| `GITHUB_TOKEN` | empty | optional, raises quota from 60 to 5,000/hr |
| `DEMO_MODE` | `false` | serve synthetic data, no network calls |
| `MAX_PAGES` | `5` | pagination ceiling per query |
| `PR_SAMPLE` | `100` | how many recent PRs and issues to analyze |
| `CACHE_TTL` | `900` | seconds before an entry is revalidated |
| `BIND_HOST` / `BIND_PORT` | `127.0.0.1` / `8090` | server bind |

## Notes on handling the token

- **It never reaches the browser.** The page calls this service; this service
  calls GitHub. No endpoint returns the token, and `/api/config` reports only
  whether one is present.
- **Read-only scopes are enough.** Public repository metrics need no scopes at
  all. Grant `repo` (classic) or `Contents:read` (fine-grained) only if you
  point it at private repositories.
- **Loopback by default.** Binding to `0.0.0.0` publishes an endpoint that
  spends your quota and, with a token set, reads private repositories using
  your identity.
- **Owner and repo names are validated** against `[A-Za-z0-9._-]` before they
  are interpolated into an API path, so a crafted name cannot traverse into a
  different endpoint.
- **The cache holds API responses in plaintext** under `data/cache`. Clear it
  with `DELETE /api/cache` after pointing the tool at anything private.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q
```

An `httpx.MockTransport` stands in for GitHub, including 202 polling, ETag
revalidation, quota exhaustion, and the org-to-user fallback. The suite runs
in CI with no token and no network.

## Extending

- **Trend storage.** Snapshot `/api/repo/...` on a schedule and diff runs to
  track whether cycle time is improving.
- **GraphQL for reviews.** Review latency needs per-PR review data, which is
  cheap in one GraphQL query and expensive in REST. Add it as a second client.
- **Team views.** `summarize_owner_repos` already aggregates per owner; group
  by team by intersecting with `/orgs/{org}/teams/{team}/repos`.
