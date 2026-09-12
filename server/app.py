"""HTTP layer.

The token never leaves this process: the browser talks to this server, this
server talks to GitHub. No credential is embedded in the page or returned by
any endpoint, and /api/config reports only whether a token is present.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse

from . import metrics
from .cache import DiskCache
from .config import ROOT, settings
from .demo import demo_transport
from .github_client import GitHubClient, GitHubError, RateLimited, validate_name

WEB_DIR = ROOT / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    cache = DiskCache(settings.cache_dir, settings.cache_ttl, settings.cache_enabled)
    app.state.cache = cache
    app.state.client = GitHubClient(
        token=settings.token,
        api_base=settings.api_base,
        cache=cache,
        timeout=settings.request_timeout,
        max_retries=settings.max_retries,
        user_agent=settings.user_agent,
        transport=demo_transport() if settings.demo_mode else None,
    )
    yield
    await app.state.client.aclose()


app = FastAPI(title="GitHub Analytics Dashboard", version="1.0.0", lifespan=lifespan)


def _client() -> GitHubClient:
    return app.state.client


def _handle(exc: GitHubError) -> HTTPException:
    if isinstance(exc, RateLimited):
        return HTTPException(status_code=429, detail=str(exc))
    return HTTPException(status_code=exc.status or 502, detail=str(exc))


@app.get("/")
async def index():
    page = WEB_DIR / "index.html"
    if not page.exists():
        return JSONResponse({"detail": "web/index.html not found"}, status_code=404)
    return FileResponse(page)


@app.get("/api/config")
async def config():
    """Never returns the token itself, only whether one is configured."""
    return {
        "demo_mode": settings.demo_mode,
        "authenticated": settings.authenticated,
        "api_base": settings.api_base,
        "cache": app.state.cache.stats(),
        "hourly_quota": 5000 if settings.authenticated else 60,
    }


@app.get("/api/rate-limit")
async def rate_limit():
    try:
        payload = await _client().rate_limit()
    except GitHubError as exc:
        raise _handle(exc) from exc
    core = (payload.get("resources", {}) or {}).get("core", {})
    return {"core": core, "counters": _client().counters.as_dict()}


@app.get("/api/repo/{owner}/{name}")
async def repo_analytics(
    owner: str,
    name: str,
    include_prs: bool = Query(True, description="Costs extra API calls"),
):
    client = _client()
    try:
        owner, name = validate_name(owner, "owner"), validate_name(name, "repo")
        repo = await client.repo(owner, name)

        # Stats endpoints are independent; fetch concurrently.
        contributors, activity, punch, frequency, languages = await asyncio.gather(
            client.contributors_stats(owner, name),
            client.commit_activity(owner, name),
            client.punch_card(owner, name),
            client.code_frequency(owner, name),
            client.languages(owner, name),
            return_exceptions=True,
        )

        def unwrap(value):
            return None if isinstance(value, Exception) else value

        pulls, issues = [], []
        if include_prs:
            pulls, issues = await asyncio.gather(
                client.pull_requests(owner, name, settings.pr_sample),
                client.issues(owner, name, settings.pr_sample),
                return_exceptions=True,
            )
            pulls = [] if isinstance(pulls, Exception) else pulls
            issues = [] if isinstance(issues, Exception) else issues

    except GitHubError as exc:
        raise _handle(exc) from exc

    return {
        "repo": metrics.summarize_repo(repo),
        "commit_activity": metrics.summarize_commit_activity(unwrap(activity)),
        "punch_card": metrics.summarize_punch_card(unwrap(punch)),
        "code_frequency": metrics.summarize_code_frequency(unwrap(frequency)),
        "contributors": metrics.summarize_contributors(unwrap(contributors)),
        "pull_requests": metrics.summarize_pull_requests(pulls),
        "issues": metrics.summarize_issues(issues),
        "languages": metrics.summarize_languages(unwrap(languages) or {}),
        "meta": {
            "rate_limit": client.rate.as_dict(),
            "counters": client.counters.as_dict(),
        },
    }


@app.get("/api/owner/{owner}")
async def owner_analytics(owner: str, limit: int = Query(100, ge=1, le=300)):
    client = _client()
    try:
        owner = validate_name(owner, "owner")
        repos = await client.owner_repos(owner, limit)
    except GitHubError as exc:
        raise _handle(exc) from exc

    return {
        "owner": owner,
        "summary": metrics.summarize_owner_repos(repos),
        "meta": {"rate_limit": client.rate.as_dict(), "counters": client.counters.as_dict()},
    }


@app.delete("/api/cache")
async def clear_cache():
    return {"cleared": app.state.cache.clear()}


def main() -> None:
    import uvicorn

    uvicorn.run("server.app:app", host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
