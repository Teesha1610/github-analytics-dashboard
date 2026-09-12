"""Runtime configuration, all overridable by environment variable."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    # GitHub API
    api_base: str = field(default_factory=lambda: _env("GITHUB_API_BASE", "https://api.github.com"))
    token: str = field(default_factory=lambda: _env("GITHUB_TOKEN", ""))
    user_agent: str = field(default_factory=lambda: _env("USER_AGENT", "github-analytics-dashboard"))
    request_timeout: int = field(default_factory=lambda: _env_int("REQUEST_TIMEOUT", 30))
    max_retries: int = field(default_factory=lambda: _env_int("MAX_RETRIES", 3))

    # How much history to pull
    max_pages: int = field(default_factory=lambda: _env_int("MAX_PAGES", 5))
    per_page: int = field(default_factory=lambda: _env_int("PER_PAGE", 100))
    pr_sample: int = field(default_factory=lambda: _env_int("PR_SAMPLE", 100))

    # Caching. Stats endpoints are expensive and change slowly.
    cache_dir: Path = field(default_factory=lambda: Path(_env("CACHE_DIR", str(ROOT / "data" / "cache"))))
    cache_ttl: int = field(default_factory=lambda: _env_int("CACHE_TTL", 900))
    cache_enabled: bool = field(default_factory=lambda: _env_bool("CACHE_ENABLED", True))

    # Guard rails on quota burn
    rate_limit_floor: int = field(default_factory=lambda: _env_int("RATE_LIMIT_FLOOR", 50))

    # Demo mode serves synthetic data so the dashboard runs without a token
    demo_mode: bool = field(default_factory=lambda: _env_bool("DEMO_MODE", False))

    # Server
    host: str = field(default_factory=lambda: _env("BIND_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _env_int("BIND_PORT", 8090))

    @property
    def authenticated(self) -> bool:
        return bool(self.token)


settings = Settings()
