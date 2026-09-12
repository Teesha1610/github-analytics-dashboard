"""Aggregation layer.

Every function here is pure: raw API payload in, plain dict out. No network, no
client, no globals. That keeps the interesting logic testable without touching
GitHub, and it means the same functions serve the HTTP API and the CLI.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone

DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def hours_between(start: str | None, end: str | None) -> float | None:
    a, b = parse_ts(start), parse_ts(end)
    if not a or not b:
        return None
    return (b - a).total_seconds() / 3600


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def _pct(part: float, whole: float) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


# ------------------------------------------------------------------ repo


def summarize_repo(repo: dict) -> dict:
    created = parse_ts(repo.get("created_at"))
    pushed = parse_ts(repo.get("pushed_at"))
    now = datetime.now(timezone.utc)
    return {
        "full_name": repo.get("full_name"),
        "description": repo.get("description"),
        "html_url": repo.get("html_url"),
        "stars": repo.get("stargazers_count", 0),
        "forks": repo.get("forks_count", 0),
        "watchers": repo.get("subscribers_count", repo.get("watchers_count", 0)),
        "open_issues": repo.get("open_issues_count", 0),
        "size_kb": repo.get("size", 0),
        "default_branch": repo.get("default_branch"),
        "license": (repo.get("license") or {}).get("spdx_id"),
        "archived": repo.get("archived", False),
        "primary_language": repo.get("language"),
        "created_at": repo.get("created_at"),
        "pushed_at": repo.get("pushed_at"),
        "age_days": (now - created).days if created else None,
        "days_since_push": (now - pushed).days if pushed else None,
    }


# -------------------------------------------------------------- activity


def summarize_commit_activity(weeks: list | None) -> dict:
    """GitHub returns 52 entries: {week, total, days[7]}."""
    if not weeks:
        return {"available": False, "weeks": [], "total_commits": 0}

    series = [
        {"week": w.get("week"), "total": w.get("total", 0), "days": w.get("days", [])}
        for w in weeks
    ]
    totals = [w["total"] for w in series]
    recent = sum(totals[-4:])
    prior = sum(totals[-8:-4])
    busiest = max(series, key=lambda w: w["total"]) if series else None

    return {
        "available": True,
        "weeks": series,
        "total_commits": sum(totals),
        "weekly_mean": round(statistics.mean(totals), 1) if totals else 0,
        "last_4_weeks": recent,
        "prior_4_weeks": prior,
        "trend_pct": _pct(recent - prior, prior) if prior else None,
        "busiest_week": busiest,
        "silent_weeks": sum(1 for t in totals if t == 0),
    }


def summarize_punch_card(entries: list | None) -> dict:
    """Entries are [day, hour, commits] triples, 168 of them."""
    if not entries:
        return {"available": False, "matrix": []}

    matrix = [[0] * 24 for _ in range(7)]
    for day, hour, count in entries:
        if 0 <= day < 7 and 0 <= hour < 24:
            matrix[day][hour] = count

    total = sum(sum(row) for row in matrix)
    weekend = sum(matrix[0]) + sum(matrix[6])
    after_hours = sum(
        matrix[d][h] for d in range(7) for h in list(range(0, 8)) + list(range(19, 24))
    )

    peak_day, peak_hour, peak_count = 0, 0, 0
    for d in range(7):
        for h in range(24):
            if matrix[d][h] > peak_count:
                peak_day, peak_hour, peak_count = d, h, matrix[d][h]

    return {
        "available": True,
        "matrix": matrix,
        "total": total,
        "peak": {"day": DAY_NAMES[peak_day], "hour": peak_hour, "commits": peak_count},
        "weekend_pct": _pct(weekend, total),
        "after_hours_pct": _pct(after_hours, total),
        "by_day": [{"day": DAY_NAMES[d], "commits": sum(matrix[d])} for d in range(7)],
    }


def summarize_code_frequency(weeks: list | None) -> dict:
    """Entries are [unix_week, additions, deletions(negative)]."""
    if not weeks:
        return {"available": False, "weeks": []}

    series = [
        {"week": w[0], "additions": w[1], "deletions": abs(w[2])}
        for w in weeks
        if isinstance(w, list) and len(w) >= 3
    ]
    additions = sum(w["additions"] for w in series)
    deletions = sum(w["deletions"] for w in series)
    return {
        "available": True,
        "weeks": series[-52:],
        "total_additions": additions,
        "total_deletions": deletions,
        "net_lines": additions - deletions,
        "churn_ratio": round(deletions / additions, 2) if additions else None,
    }


# ---------------------------------------------------------- contributors


def summarize_contributors(stats: list | None, top_n: int = 10) -> dict:
    """Contributor stats: {author, total, weeks[]}."""
    if not stats:
        return {"available": False, "contributors": []}

    people = [
        {
            "login": (c.get("author") or {}).get("login", "unknown"),
            "avatar": (c.get("author") or {}).get("avatar_url"),
            "commits": c.get("total", 0),
            "additions": sum(w.get("a", 0) for w in c.get("weeks", [])),
            "deletions": sum(w.get("d", 0) for w in c.get("weeks", [])),
            "active_weeks": sum(1 for w in c.get("weeks", []) if w.get("c", 0) > 0),
        }
        for c in stats
    ]
    people.sort(key=lambda p: p["commits"], reverse=True)
    total = sum(p["commits"] for p in people)

    # Bus factor: how few people account for half the commits.
    running, bus_factor = 0, 0
    for person in people:
        running += person["commits"]
        bus_factor += 1
        if running >= total / 2:
            break

    for person in people:
        person["share_pct"] = _pct(person["commits"], total)

    return {
        "available": True,
        "contributors": people[:top_n],
        "total_contributors": len(people),
        "total_commits": total,
        "bus_factor": bus_factor,
        "top_share_pct": people[0]["share_pct"] if people else 0,
    }


# ------------------------------------------------------------------- PRs


def summarize_pull_requests(pulls: list) -> dict:
    if not pulls:
        return {"available": False, "sample_size": 0}

    merged = [p for p in pulls if p.get("merged_at")]
    closed_unmerged = [p for p in pulls if p.get("state") == "closed" and not p.get("merged_at")]
    open_prs = [p for p in pulls if p.get("state") == "open"]

    cycle_hours = [
        h for p in merged if (h := hours_between(p.get("created_at"), p.get("merged_at"))) is not None
    ]
    now_iso = datetime.now(timezone.utc).isoformat()
    open_age_hours = [
        h for p in open_prs if (h := hours_between(p.get("created_at"), now_iso)) is not None
    ]

    authors: dict[str, int] = {}
    for pull in pulls:
        login = (pull.get("user") or {}).get("login", "unknown")
        authors[login] = authors.get(login, 0) + 1

    return {
        "available": True,
        "sample_size": len(pulls),
        "open": len(open_prs),
        "merged": len(merged),
        "closed_unmerged": len(closed_unmerged),
        "merge_rate_pct": _pct(len(merged), len(merged) + len(closed_unmerged)),
        "median_cycle_hours": _median(cycle_hours),
        "p90_cycle_hours": (
            round(sorted(cycle_hours)[int(len(cycle_hours) * 0.9) - 1], 1) if len(cycle_hours) >= 10 else None
        ),
        "fastest_merge_hours": round(min(cycle_hours), 1) if cycle_hours else None,
        "slowest_merge_hours": round(max(cycle_hours), 1) if cycle_hours else None,
        "median_open_age_hours": _median(open_age_hours),
        "stale_open_over_30d": sum(1 for h in open_age_hours if h > 720),
        "top_authors": sorted(
            ({"login": k, "pull_requests": v} for k, v in authors.items()),
            key=lambda a: a["pull_requests"],
            reverse=True,
        )[:10],
    }


def summarize_issues(issues: list) -> dict:
    if not issues:
        return {"available": False, "sample_size": 0}

    closed = [i for i in issues if i.get("closed_at")]
    open_issues = [i for i in issues if i.get("state") == "open"]
    close_hours = [
        h for i in closed if (h := hours_between(i.get("created_at"), i.get("closed_at"))) is not None
    ]

    labels: dict[str, int] = {}
    for issue in issues:
        for label in issue.get("labels", []):
            name = label.get("name") if isinstance(label, dict) else str(label)
            labels[name] = labels.get(name, 0) + 1

    return {
        "available": True,
        "sample_size": len(issues),
        "open": len(open_issues),
        "closed": len(closed),
        "median_close_hours": _median(close_hours),
        "top_labels": sorted(
            ({"label": k, "count": v} for k, v in labels.items()), key=lambda x: x["count"], reverse=True
        )[:8],
    }


def summarize_languages(languages: dict) -> dict:
    total = sum(languages.values()) if languages else 0
    if not total:
        return {"available": False, "languages": []}
    items = sorted(languages.items(), key=lambda kv: kv[1], reverse=True)
    return {
        "available": True,
        "total_bytes": total,
        "languages": [
            {"name": name, "bytes": size, "share_pct": _pct(size, total)} for name, size in items[:10]
        ],
    }


# ------------------------------------------------------------- org rollup


def summarize_owner_repos(repos: list, top_n: int = 15) -> dict:
    if not repos:
        return {"available": False, "repos": []}

    active = [r for r in repos if not r.get("archived")]
    now = datetime.now(timezone.utc)
    rows = []
    for repo in active:
        pushed = parse_ts(repo.get("pushed_at"))
        rows.append(
            {
                "name": repo.get("name"),
                "full_name": repo.get("full_name"),
                "stars": repo.get("stargazers_count", 0),
                "forks": repo.get("forks_count", 0),
                "open_issues": repo.get("open_issues_count", 0),
                "language": repo.get("language"),
                "days_since_push": (now - pushed).days if pushed else None,
                "size_kb": repo.get("size", 0),
            }
        )
    rows.sort(key=lambda r: r["stars"], reverse=True)

    languages: dict[str, int] = {}
    for repo in active:
        lang = repo.get("language")
        if lang:
            languages[lang] = languages.get(lang, 0) + 1

    dormant = [r for r in rows if (r["days_since_push"] or 0) > 180]

    return {
        "available": True,
        "total_repos": len(repos),
        "active_repos": len(active),
        "archived_repos": len(repos) - len(active),
        "total_stars": sum(r["stars"] for r in rows),
        "total_open_issues": sum(r["open_issues"] for r in rows),
        "dormant_over_180d": len(dormant),
        "languages": sorted(
            ({"name": k, "repos": v} for k, v in languages.items()), key=lambda x: x["repos"], reverse=True
        )[:10],
        "repos": rows[:top_n],
    }
