"""Offline demo mode.

Set DEMO_MODE=true and the client talks to a synthetic GitHub instead of the
real one. Useful for trying the dashboard without a token, for screenshots, and
for demonstrating the UI when the quota is exhausted. Nothing here touches the
network.
"""

from __future__ import annotations

import math
import random
import time

import httpx

WEEK = 604800
NOW = int(time.time())
AUTHORS = ["dana-w", "kenji", "priya-r", "marcus", "lin", "tomas", "ayo", "sara-k", "nadia", "igor"]


def _rate_headers(remaining: int = 4321) -> dict:
    return {
        "x-ratelimit-limit": "5000",
        "x-ratelimit-remaining": str(remaining),
        "x-ratelimit-reset": str(NOW + 2400),
        "x-ratelimit-used": str(5000 - remaining),
        "x-ratelimit-resource": "core",
    }


def _repo(full_name: str) -> dict:
    owner, _, name = full_name.partition("/")
    return {
        "full_name": full_name,
        "description": "Demo data. Set GITHUB_TOKEN and unset DEMO_MODE to query the real API.",
        "html_url": f"https://github.com/{full_name}",
        "stargazers_count": 18420,
        "forks_count": 1203,
        "subscribers_count": 312,
        "open_issues_count": 147,
        "size": 92418,
        "default_branch": "main",
        "license": {"spdx_id": "Apache-2.0"},
        "archived": False,
        "language": "Python",
        "created_at": "2019-04-11T09:12:00Z",
        "pushed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 36000)),
        "name": name or owner,
    }


def _commit_activity(rng: random.Random) -> list:
    weeks = []
    for i in range(52):
        seasonal = 18 + 10 * math.sin(i / 7)
        noise = rng.gauss(0, 5)
        total = max(0, int(seasonal + noise + (8 if i > 44 else 0)))
        days = [0] * 7
        for _ in range(total):
            days[rng.choices(range(7), weights=[1, 5, 6, 6, 6, 4, 1])[0]] += 1
        weeks.append({"week": NOW - (51 - i) * WEEK, "total": total, "days": days})
    return weeks


def _contributors(rng: random.Random) -> list:
    out = []
    for i, login in enumerate(AUTHORS):
        total = int(900 / (i + 1.4)) + rng.randint(0, 40)
        out.append(
            {
                "author": {"login": login, "avatar_url": ""},
                "total": total,
                "weeks": [
                    {"w": NOW - (51 - w) * WEEK, "c": rng.randint(0, 4), "a": rng.randint(0, 400), "d": rng.randint(0, 200)}
                    for w in range(52)
                ],
            }
        )
    return out


def _punch_card(rng: random.Random) -> list:
    entries = []
    for day in range(7):
        for hour in range(24):
            weekday = 1.0 if 1 <= day <= 5 else 0.22
            workhour = math.exp(-((hour - 14) ** 2) / 26)
            entries.append([day, hour, int(weekday * workhour * 60 + rng.randint(0, 4))])
    return entries


def _code_frequency(rng: random.Random) -> list:
    return [
        [NOW - (51 - i) * WEEK, rng.randint(200, 4200), -rng.randint(100, 3000)]
        for i in range(52)
    ]


def _pulls(rng: random.Random) -> list:
    pulls = []
    for i in range(100):
        created = NOW - rng.randint(3600, 90 * 86400)
        state = rng.choices(["closed", "open"], weights=[85, 15])[0]
        merged = None
        if state == "closed" and rng.random() < 0.82:
            merged = created + rng.randint(1800, 9 * 86400)
        pulls.append(
            {
                "number": 5000 - i,
                "state": state,
                "user": {"login": rng.choice(AUTHORS)},
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)),
                "merged_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(merged)) if merged else None,
            }
        )
    return pulls


def _issues(rng: random.Random) -> list:
    labels = ["bug", "enhancement", "docs", "good first issue", "needs triage", "performance"]
    issues = []
    for i in range(100):
        created = NOW - rng.randint(3600, 120 * 86400)
        closed = created + rng.randint(7200, 25 * 86400) if rng.random() < 0.7 else None
        issues.append(
            {
                "number": 9000 - i,
                "state": "closed" if closed else "open",
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(created)),
                "closed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(closed)) if closed else None,
                "labels": [{"name": rng.choice(labels)} for _ in range(rng.randint(0, 2))],
            }
        )
    return issues


def _owner_repos(rng: random.Random, owner: str) -> list:
    names = ["core", "cli", "docs", "sdk-python", "sdk-js", "examples", "infra", "website", "legacy-api", "playground"]
    langs = ["Python", "TypeScript", "Go", "Rust", None]
    return [
        {
            "name": name,
            "full_name": f"{owner}/{name}",
            "stargazers_count": rng.randint(3, 9000),
            "forks_count": rng.randint(0, 600),
            "open_issues_count": rng.randint(0, 180),
            "language": rng.choice(langs),
            "pushed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - rng.randint(1, 400) * 86400)),
            "size": rng.randint(100, 90000),
            "archived": name == "legacy-api",
        }
        for name in names
    ]


def demo_transport(seed: int = 7) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        rng = random.Random(seed + len(path))
        headers = _rate_headers()

        if path == "/rate_limit":
            return httpx.Response(
                200,
                json={"resources": {"core": {"limit": 5000, "remaining": 4321, "reset": NOW + 2400}}},
                headers=headers,
            )

        parts = [p for p in path.split("/") if p]
        if parts[:1] == ["repos"] and len(parts) >= 3:
            full_name = f"{parts[1]}/{parts[2]}"
            tail = "/".join(parts[3:])
            if tail == "":
                return httpx.Response(200, json=_repo(full_name), headers=headers)
            if tail == "languages":
                return httpx.Response(200, json={"Python": 812_000, "HTML": 96_000, "Shell": 21_000, "Dockerfile": 4_100}, headers=headers)
            if tail == "stats/commit_activity":
                return httpx.Response(200, json=_commit_activity(rng), headers=headers)
            if tail == "stats/contributors":
                return httpx.Response(200, json=_contributors(rng), headers=headers)
            if tail == "stats/punch_card":
                return httpx.Response(200, json=_punch_card(rng), headers=headers)
            if tail == "stats/code_frequency":
                return httpx.Response(200, json=_code_frequency(rng), headers=headers)
            if tail == "pulls":
                page = int(request.url.params.get("page", 1))
                return httpx.Response(200, json=_pulls(rng) if page == 1 else [], headers=headers)
            if tail == "issues":
                page = int(request.url.params.get("page", 1))
                return httpx.Response(200, json=_issues(rng) if page == 1 else [], headers=headers)

        if parts[:1] in (["orgs"], ["users"]) and len(parts) >= 3 and parts[2] == "repos":
            page = int(request.url.params.get("page", 1))
            return httpx.Response(200, json=_owner_repos(rng, parts[1]) if page == 1 else [], headers=headers)

        return httpx.Response(404, json={"message": "Not Found in demo mode"}, headers=headers)

    return httpx.MockTransport(handler)
