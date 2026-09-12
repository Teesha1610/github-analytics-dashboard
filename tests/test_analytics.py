"""Tests run without network access: httpx MockTransport impersonates GitHub."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from server import metrics
from server.cache import DiskCache
from server.github_client import GitHubClient, GitHubError, RateLimited, validate_name

NOW = int(time.time())


def rate_headers(remaining: int = 4999) -> dict:
    return {
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": str(remaining),
        "x-ratelimit-reset": str(NOW + 3600),
        "x-ratelimit-used": str(5000 - remaining),
        "x-ratelimit-resource": "core",
    }


REPO = {
    "full_name": "octo/demo",
    "description": "A demo repository",
    "html_url": "https://github.com/octo/demo",
    "stargazers_count": 1200,
    "forks_count": 87,
    "subscribers_count": 40,
    "open_issues_count": 13,
    "size": 4096,
    "default_branch": "main",
    "license": {"spdx_id": "MIT"},
    "archived": False,
    "language": "Python",
    "created_at": "2020-01-01T00:00:00Z",
    "pushed_at": "2026-09-01T00:00:00Z",
}


def github_transport(state: dict | None = None) -> httpx.MockTransport:
    """Fake GitHub. `state` lets a test drive 202 polling and ETag behavior."""
    state = state if state is not None else {}

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        state.setdefault("calls", []).append(path)

        if path == "/repos/octo/demo":
            if request.headers.get("If-None-Match") == 'W/"abc"':
                return httpx.Response(304, headers=rate_headers())
            return httpx.Response(200, json=REPO, headers={**rate_headers(), "etag": 'W/"abc"'})

        if path == "/repos/octo/demo/stats/commit_activity":
            state["activity_calls"] = state.get("activity_calls", 0) + 1
            if state.get("activity_202_until", 0) >= state["activity_calls"]:
                return httpx.Response(202, headers=rate_headers())
            weeks = [{"week": NOW - (51 - i) * 604800, "total": i % 12, "days": [0] * 7} for i in range(52)]
            return httpx.Response(200, json=weeks, headers=rate_headers())

        if path == "/repos/octo/demo/stats/contributors":
            return httpx.Response(
                200,
                json=[
                    {"author": {"login": "ana"}, "total": 300, "weeks": [{"c": 5, "a": 100, "d": 20}]},
                    {"author": {"login": "ben"}, "total": 150, "weeks": [{"c": 3, "a": 50, "d": 10}]},
                    {"author": {"login": "cai"}, "total": 50, "weeks": [{"c": 0, "a": 5, "d": 1}]},
                ],
                headers=rate_headers(),
            )

        if path == "/repos/octo/demo/stats/punch_card":
            entries = [[d, h, (d * h) % 7] for d in range(7) for h in range(24)]
            return httpx.Response(200, json=entries, headers=rate_headers())

        if path == "/repos/octo/demo/stats/code_frequency":
            return httpx.Response(
                200, json=[[NOW - 604800, 500, -200], [NOW, 300, -100]], headers=rate_headers()
            )

        if path == "/repos/octo/demo/languages":
            return httpx.Response(200, json={"Python": 90000, "HTML": 10000}, headers=rate_headers())

        if path == "/repos/octo/demo/pulls":
            page = int(request.url.params.get("page", 1))
            if page > 1:
                return httpx.Response(200, json=[], headers=rate_headers())
            return httpx.Response(
                200,
                json=[
                    {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "merged_at": "2026-08-02T00:00:00Z", "user": {"login": "ana"}},
                    {"state": "closed", "created_at": "2026-08-03T00:00:00Z", "merged_at": "2026-08-03T06:00:00Z", "user": {"login": "ben"}},
                    {"state": "closed", "created_at": "2026-08-04T00:00:00Z", "merged_at": None, "user": {"login": "ana"}},
                    {"state": "open", "created_at": "2026-01-01T00:00:00Z", "merged_at": None, "user": {"login": "cai"}},
                ],
                headers=rate_headers(),
            )

        if path == "/repos/octo/demo/issues":
            page = int(request.url.params.get("page", 1))
            if page > 1:
                return httpx.Response(200, json=[], headers=rate_headers())
            return httpx.Response(
                200,
                json=[
                    {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "closed_at": "2026-08-05T00:00:00Z", "labels": [{"name": "bug"}]},
                    {"state": "open", "created_at": "2026-08-10T00:00:00Z", "closed_at": None, "labels": [{"name": "bug"}]},
                    {"state": "open", "created_at": "2026-08-11T00:00:00Z", "closed_at": None, "labels": [], "pull_request": {}},
                ],
                headers=rate_headers(),
            )

        if path == "/orgs/ghost/repos":
            return httpx.Response(404, json={"message": "Not Found"}, headers=rate_headers())

        if path in ("/orgs/octo/repos", "/users/ghost/repos"):
            page = int(request.url.params.get("page", 1))
            if page > 1:
                return httpx.Response(200, json=[], headers=rate_headers())
            return httpx.Response(
                200,
                json=[
                    {"name": "demo", "full_name": "octo/demo", "stargazers_count": 1200, "forks_count": 87, "open_issues_count": 13, "language": "Python", "pushed_at": "2026-09-01T00:00:00Z", "size": 4096, "archived": False},
                    {"name": "old", "full_name": "octo/old", "stargazers_count": 4, "forks_count": 0, "open_issues_count": 0, "language": "Go", "pushed_at": "2024-01-01T00:00:00Z", "size": 100, "archived": False},
                    {"name": "dead", "full_name": "octo/dead", "stargazers_count": 1, "forks_count": 0, "open_issues_count": 0, "language": None, "pushed_at": "2023-01-01T00:00:00Z", "size": 10, "archived": True},
                ],
                headers=rate_headers(),
            )

        if path == "/rate_limit":
            return httpx.Response(
                200,
                json={"resources": {"core": {"limit": 5000, "remaining": 4999, "reset": NOW + 3600}}},
                headers=rate_headers(),
            )

        if path == "/repos/octo/missing":
            return httpx.Response(404, json={"message": "Not Found"}, headers=rate_headers())

        if path == "/repos/octo/limited":
            return httpx.Response(403, json={"message": "API rate limit exceeded"}, headers=rate_headers(0))

        return httpx.Response(404, json={"message": "Not Found"}, headers=rate_headers())

    return httpx.MockTransport(handler)


@pytest.fixture
def cache(tmp_path) -> DiskCache:
    return DiskCache(tmp_path / "cache", ttl=900, enabled=True)


@pytest.fixture
def client(cache) -> GitHubClient:
    return GitHubClient(token="fake", cache=cache, transport=github_transport(), max_retries=1)


# ----------------------------------------------------------------- client


@pytest.mark.asyncio
async def test_fetches_repo_and_tracks_rate_limit(client):
    repo = await client.repo("octo", "demo")
    assert repo["full_name"] == "octo/demo"
    assert client.rate.limit == 5000
    assert client.counters.requests == 1


@pytest.mark.asyncio
async def test_second_call_is_served_from_cache(client):
    await client.repo("octo", "demo")
    await client.repo("octo", "demo")
    assert client.counters.requests == 1
    assert client.counters.cache_hits == 1


@pytest.mark.asyncio
async def test_stale_entry_is_revalidated_with_etag(cache):
    client = GitHubClient(token="fake", cache=cache, transport=github_transport(), max_retries=1)
    await client.repo("octo", "demo")
    cache.ttl = 0  # force staleness
    repo = await client.repo("octo", "demo")
    assert repo["full_name"] == "octo/demo"
    assert client.counters.revalidated == 1


@pytest.mark.asyncio
async def test_stats_endpoint_polls_through_202(cache):
    state = {"activity_202_until": 1}
    client = GitHubClient(token="fake", cache=cache, transport=github_transport(state), max_retries=1)
    weeks = await client.commit_activity("octo", "demo")
    assert weeks is not None and len(weeks) == 52
    assert state["activity_calls"] == 2


@pytest.mark.asyncio
async def test_stats_returns_none_when_never_ready(cache):
    state = {"activity_202_until": 99}
    client = GitHubClient(token="fake", cache=cache, transport=github_transport(state), max_retries=1)
    assert await client.commit_activity("octo", "demo") is None


@pytest.mark.asyncio
async def test_missing_repo_raises_404(client):
    with pytest.raises(GitHubError) as exc:
        await client.repo("octo", "missing")
    assert exc.value.status == 404


@pytest.mark.asyncio
async def test_exhausted_quota_raises_rate_limited(client):
    with pytest.raises(RateLimited):
        await client.repo("octo", "limited")


@pytest.mark.asyncio
async def test_owner_repos_falls_back_from_org_to_user(client):
    repos = await client.owner_repos("ghost")
    assert [r["name"] for r in repos] == ["demo", "old", "dead"]


@pytest.mark.asyncio
async def test_pagination_stops_on_short_page(client):
    pulls = await client.pull_requests("octo", "demo", limit=100)
    assert len(pulls) == 4


def test_name_validation_rejects_traversal():
    for bad in ["../../etc", "owner/repo", "a b", "", "x" * 200]:
        with pytest.raises(GitHubError):
            validate_name(bad)
    assert validate_name("valid.name-1_2") == "valid.name-1_2"


def test_cache_key_is_stable_and_params_sensitive():
    a = DiskCache.key_for("/repos/x/y", {"page": 1})
    b = DiskCache.key_for("/repos/x/y", {"page": 1})
    c = DiskCache.key_for("/repos/x/y", {"page": 2})
    assert a == b and a != c


# ---------------------------------------------------------------- metrics


def test_summarize_repo_computes_ages():
    out = metrics.summarize_repo(REPO)
    assert out["stars"] == 1200
    assert out["license"] == "MIT"
    assert out["age_days"] > 2000


def test_commit_activity_trend():
    weeks = [{"week": i, "total": 10, "days": [0] * 7} for i in range(8)]
    weeks += [{"week": 8, "total": 20, "days": [0] * 7}] * 4
    out = metrics.summarize_commit_activity(weeks[-12:])
    assert out["available"]
    assert out["last_4_weeks"] == 80
    assert out["trend_pct"] == 100.0


def test_commit_activity_handles_unavailable():
    assert metrics.summarize_commit_activity(None)["available"] is False


def test_contributors_bus_factor():
    stats = [
        {"author": {"login": "solo"}, "total": 900, "weeks": [{"c": 1, "a": 10, "d": 1}]},
        {"author": {"login": "other"}, "total": 100, "weeks": [{"c": 1, "a": 5, "d": 0}]},
    ]
    out = metrics.summarize_contributors(stats)
    assert out["bus_factor"] == 1
    assert out["top_share_pct"] == 90.0


def test_punch_card_shape_and_peak():
    entries = [[d, h, 0] for d in range(7) for h in range(24)]
    entries[3 * 24 + 14] = [3, 14, 99]
    out = metrics.summarize_punch_card(entries)
    assert out["peak"] == {"day": "Wed", "hour": 14, "commits": 99}
    assert len(out["matrix"]) == 7 and len(out["matrix"][0]) == 24


def test_pull_request_cycle_time():
    pulls = [
        {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "merged_at": "2026-08-01T10:00:00Z", "user": {"login": "a"}},
        {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "merged_at": "2026-08-02T00:00:00Z", "user": {"login": "b"}},
        {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "merged_at": None, "user": {"login": "a"}},
    ]
    out = metrics.summarize_pull_requests(pulls)
    assert out["merged"] == 2
    assert out["closed_unmerged"] == 1
    assert out["merge_rate_pct"] == 66.7
    assert out["median_cycle_hours"] == 17.0


def test_issue_close_time_and_labels():
    out = metrics.summarize_issues(
        [
            {"state": "closed", "created_at": "2026-08-01T00:00:00Z", "closed_at": "2026-08-02T00:00:00Z", "labels": [{"name": "bug"}]},
            {"state": "open", "created_at": "2026-08-01T00:00:00Z", "closed_at": None, "labels": [{"name": "bug"}]},
        ]
    )
    assert out["median_close_hours"] == 24.0
    assert out["top_labels"][0] == {"label": "bug", "count": 2}


def test_languages_shares_sum_sensibly():
    out = metrics.summarize_languages({"Python": 750, "Go": 250})
    assert out["languages"][0]["share_pct"] == 75.0


def test_owner_rollup_excludes_archived():
    repos = [
        {"name": "a", "stargazers_count": 10, "open_issues_count": 1, "language": "Python", "pushed_at": "2026-09-01T00:00:00Z", "archived": False, "size": 1, "forks_count": 0},
        {"name": "b", "stargazers_count": 5, "open_issues_count": 0, "language": "Go", "pushed_at": "2023-01-01T00:00:00Z", "archived": False, "size": 1, "forks_count": 0},
        {"name": "c", "stargazers_count": 99, "open_issues_count": 0, "language": "Go", "pushed_at": "2026-01-01T00:00:00Z", "archived": True, "size": 1, "forks_count": 0},
    ]
    out = metrics.summarize_owner_repos(repos)
    assert out["active_repos"] == 2
    assert out["archived_repos"] == 1
    assert out["total_stars"] == 15
    assert out["dormant_over_180d"] == 1


def test_hours_between_handles_bad_input():
    assert metrics.hours_between(None, "2026-01-01T00:00:00Z") is None
    assert metrics.hours_between("nonsense", "2026-01-01T00:00:00Z") is None


# ----------------------------------------------------------------- server


@pytest.fixture
def api(tmp_path, monkeypatch):
    from server import app as app_module

    with TestClient(app_module.app) as test_client:
        app_module.app.state.cache = DiskCache(tmp_path / "c", 900, True)
        app_module.app.state.client = GitHubClient(
            token="fake",
            cache=app_module.app.state.cache,
            transport=github_transport(),
            max_retries=1,
        )
        yield test_client


def test_index_page_served(api):
    res = api.get("/")
    assert res.status_code == 200
    assert "GitHub Analytics" in res.text


def test_config_never_leaks_the_token(api):
    body = api.get("/api/config").json()
    assert "token" not in json.dumps(body).lower() or body.get("authenticated") in (True, False)
    assert "fake" not in json.dumps(body)


def test_repo_endpoint_returns_all_sections(api):
    body = api.get("/api/repo/octo/demo").json()
    for key in ("repo", "commit_activity", "punch_card", "contributors", "pull_requests", "issues", "languages"):
        assert key in body
    assert body["repo"]["full_name"] == "octo/demo"
    assert body["contributors"]["bus_factor"] >= 1
    assert body["meta"]["rate_limit"]["limit"] == 5000


def test_repo_endpoint_can_skip_pr_calls(api):
    body = api.get("/api/repo/octo/demo?include_prs=false").json()
    assert body["pull_requests"]["available"] is False


def test_missing_repo_returns_404(api):
    assert api.get("/api/repo/octo/missing").status_code == 404


def test_invalid_owner_is_rejected(api):
    assert api.get("/api/repo/..%2F..%2Fetc/passwd").status_code in (400, 404)


def test_owner_endpoint(api):
    body = api.get("/api/owner/octo").json()
    assert body["summary"]["active_repos"] == 2


def test_cache_can_be_cleared(api):
    api.get("/api/repo/octo/demo")
    assert api.delete("/api/cache").json()["cleared"] >= 0
