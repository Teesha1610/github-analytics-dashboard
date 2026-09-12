"""GitHub REST v3 client.

Three things make this harder than a plain wrapper, and each is handled here:

1. The /stats/ endpoints return 202 with an empty body the first time they are
   asked, while GitHub computes the numbers in the background. You have to poll.
2. Quota is 60 requests an hour unauthenticated and 5,000 with a token, so
   conditional requests matter: a 304 costs nothing against the limit.
3. Secondary rate limits return 403 with a Retry-After header and are separate
   from the primary quota.
"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .cache import CacheEntry, DiskCache

NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
STATS_MAX_POLLS = 4
STATS_POLL_DELAY = 1.5


class GitHubError(RuntimeError):
    """API call failed in a way the caller should surface to the user."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class RateLimited(GitHubError):
    def __init__(self, message: str, reset_at: float | None = None) -> None:
        super().__init__(message, status=403)
        self.reset_at = reset_at


def validate_name(value: str, kind: str = "name") -> str:
    """Reject anything that could escape the intended API path."""
    value = (value or "").strip()
    if not NAME_PATTERN.match(value):
        raise GitHubError(
            f"invalid {kind}: only letters, digits, dot, underscore and hyphen are allowed",
            status=400,
        )
    return value


@dataclass
class RateLimitState:
    limit: int = 0
    remaining: int = 0
    reset: float = 0.0
    used: int = 0
    resource: str = "core"

    @property
    def known(self) -> bool:
        """False when no live call has been made yet, e.g. everything was cached."""
        return self.limit > 0

    def as_dict(self) -> dict:
        return {
            "known": self.known,
            "limit": self.limit,
            "remaining": self.remaining,
            "used": self.used,
            "reset_epoch": self.reset,
            "reset_in_seconds": max(0, int(self.reset - time.time())) if self.reset else 0,
            "resource": self.resource,
        }


@dataclass
class Counters:
    requests: int = 0
    cache_hits: int = 0
    revalidated: int = 0
    retries: int = 0

    def as_dict(self) -> dict:
        return {
            "api_requests": self.requests,
            "cache_hits": self.cache_hits,
            "revalidated_304": self.revalidated,
            "retries": self.retries,
        }


class GitHubClient:
    def __init__(
        self,
        token: str = "",
        api_base: str = "https://api.github.com",
        cache: DiskCache | None = None,
        timeout: int = 30,
        max_retries: int = 3,
        user_agent: str = "github-analytics-dashboard",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_base = api_base.rstrip("/")
        self.cache = cache
        self.max_retries = max_retries
        self._token = token
        self.rate = RateLimitState()
        self.counters = Counters()

        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": user_agent,
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        self._client = httpx.AsyncClient(
            base_url=self.api_base,
            headers=headers,
            timeout=httpx.Timeout(timeout, connect=10.0),
            transport=transport,
            follow_redirects=True,
        )

    @property
    def authenticated(self) -> bool:
        return bool(self._token)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> "GitHubClient":
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.aclose()

    # ------------------------------------------------------------- internals

    def _absorb_rate_headers(self, response: httpx.Response) -> None:
        headers = response.headers
        if "x-ratelimit-limit" in headers:
            try:
                self.rate = RateLimitState(
                    limit=int(headers.get("x-ratelimit-limit", 0)),
                    remaining=int(headers.get("x-ratelimit-remaining", 0)),
                    reset=float(headers.get("x-ratelimit-reset", 0)),
                    used=int(headers.get("x-ratelimit-used", 0)),
                    resource=headers.get("x-ratelimit-resource", "core"),
                )
            except ValueError:
                pass

    async def _raw_get(self, path: str, params: dict | None, etag: str | None) -> httpx.Response:
        headers = {"If-None-Match": etag} if etag else None
        delay = 1.0
        last_error: Exception | None = None

        for attempt in range(self.max_retries):
            try:
                response = await self._client.get(path, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_error = exc
                self.counters.retries += 1
                await asyncio.sleep(delay)
                delay *= 2
                continue

            self.counters.requests += 1
            self._absorb_rate_headers(response)

            # Secondary rate limit, or primary exhaustion.
            if response.status_code in (403, 429):
                retry_after = response.headers.get("retry-after")
                if retry_after and attempt < self.max_retries - 1:
                    self.counters.retries += 1
                    await asyncio.sleep(min(float(retry_after), 30.0))
                    continue
                if self.rate.remaining == 0:
                    raise RateLimited(
                        "GitHub rate limit exhausted. "
                        + (
                            "Wait for the reset, or reduce the query."
                            if self.authenticated
                            else "Set GITHUB_TOKEN to raise the limit from 60 to 5,000 per hour."
                        ),
                        reset_at=self.rate.reset,
                    )

            if response.status_code >= 500 and attempt < self.max_retries - 1:
                self.counters.retries += 1
                await asyncio.sleep(delay)
                delay *= 2
                continue

            return response

        raise GitHubError(f"request to {path} failed after {self.max_retries} attempts: {last_error}")

    async def get(self, path: str, params: dict | None = None, use_cache: bool = True) -> Any:
        """One GET, cache-aware, returning parsed JSON."""
        cache_key = DiskCache.key_for(path, params) if (self.cache and use_cache) else None
        entry: CacheEntry | None = self.cache.get(cache_key) if cache_key else None

        if entry and entry.fresh(self.cache.ttl):
            self.counters.cache_hits += 1
            return entry.payload

        response = await self._raw_get(path, params, entry.etag if entry else None)

        if response.status_code == 304 and entry:
            self.counters.revalidated += 1
            self.cache.touch(entry)
            return entry.payload

        if response.status_code == 404:
            raise GitHubError(f"not found: {path}", status=404)
        if response.status_code == 401:
            raise GitHubError("GitHub rejected the token. Check GITHUB_TOKEN.", status=401)
        if response.status_code >= 400:
            detail = ""
            try:
                detail = response.json().get("message", "")
            except ValueError:
                detail = response.text[:200]
            raise GitHubError(f"GitHub returned {response.status_code}: {detail}", status=response.status_code)

        payload = response.json() if response.content else None
        if cache_key:
            self.cache.set(cache_key, payload, response.headers.get("etag"), response.status_code)
        return payload

    async def get_stats(self, path: str, params: dict | None = None) -> Any:
        """Stats endpoints answer 202 while GitHub computes. Poll, then give up."""
        cache_key = DiskCache.key_for(path, params) if self.cache else None
        entry = self.cache.get(cache_key) if cache_key else None
        if entry and entry.fresh(self.cache.ttl):
            self.counters.cache_hits += 1
            return entry.payload

        for attempt in range(STATS_MAX_POLLS):
            response = await self._raw_get(path, params, None)
            if response.status_code == 202 or not response.content:
                if attempt < STATS_MAX_POLLS - 1:
                    await asyncio.sleep(STATS_POLL_DELAY)
                    continue
                return None  # still computing; caller renders a placeholder
            if response.status_code == 404:
                raise GitHubError(f"not found: {path}", status=404)
            if response.status_code >= 400:
                raise GitHubError(f"GitHub returned {response.status_code} for {path}", status=response.status_code)

            payload = response.json()
            if cache_key:
                self.cache.set(cache_key, payload, response.headers.get("etag"))
            return payload
        return None

    async def paginate(self, path: str, params: dict | None = None, max_pages: int = 5) -> list:
        """Walk Link-header pagination, capped so one query cannot drain the quota."""
        params = dict(params or {})
        params.setdefault("per_page", 100)
        collected: list = []

        for page in range(1, max_pages + 1):
            params["page"] = page
            batch = await self.get(path, params)
            if not isinstance(batch, list) or not batch:
                break
            collected.extend(batch)
            if len(batch) < params["per_page"]:
                break
        return collected

    # ------------------------------------------------------------- endpoints

    async def repo(self, owner: str, name: str) -> dict:
        return await self.get(f"/repos/{validate_name(owner, 'owner')}/{validate_name(name, 'repo')}")

    async def languages(self, owner: str, name: str) -> dict:
        return await self.get(f"/repos/{owner}/{name}/languages") or {}

    async def contributors_stats(self, owner: str, name: str) -> list | None:
        return await self.get_stats(f"/repos/{owner}/{name}/stats/contributors")

    async def commit_activity(self, owner: str, name: str) -> list | None:
        return await self.get_stats(f"/repos/{owner}/{name}/stats/commit_activity")

    async def punch_card(self, owner: str, name: str) -> list | None:
        return await self.get_stats(f"/repos/{owner}/{name}/stats/punch_card")

    async def code_frequency(self, owner: str, name: str) -> list | None:
        return await self.get_stats(f"/repos/{owner}/{name}/stats/code_frequency")

    async def pull_requests(self, owner: str, name: str, limit: int = 100) -> list:
        pages = max(1, -(-limit // 100))
        pulls = await self.paginate(
            f"/repos/{owner}/{name}/pulls",
            {"state": "all", "sort": "updated", "direction": "desc", "per_page": 100},
            max_pages=pages,
        )
        return pulls[:limit]

    async def issues(self, owner: str, name: str, limit: int = 100) -> list:
        pages = max(1, -(-limit // 100))
        items = await self.paginate(
            f"/repos/{owner}/{name}/issues",
            {"state": "all", "sort": "updated", "direction": "desc", "per_page": 100},
            max_pages=pages,
        )
        return [i for i in items if "pull_request" not in i][:limit]

    async def owner_repos(self, owner: str, limit: int = 100) -> list:
        owner = validate_name(owner, "owner")
        try:
            return await self.paginate(
                f"/orgs/{owner}/repos", {"sort": "updated", "per_page": 100}, max_pages=max(1, -(-limit // 100))
            )
        except GitHubError as exc:
            if exc.status != 404:
                raise
        return await self.paginate(
            f"/users/{owner}/repos", {"sort": "updated", "per_page": 100}, max_pages=max(1, -(-limit // 100))
        )

    async def rate_limit(self) -> dict:
        return await self.get("/rate_limit", use_cache=False)
