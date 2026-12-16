"""App settings from environment / .env. One Settings object, read everywhere via get_settings()."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import structlog
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
CRAWLER_TOKEN = "DeelSignalBot"  # the User-agent name robots.txt rules are matched against


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    demo_mode: bool = True
    db_path: Path = ROOT / "var" / "deel_signal.db"
    scoring_config: Path = ROOT / "config" / "scoring.yaml"  # defaults, committed
    scoring_override: Path = ROOT / "var" / "scoring.yaml"  # weights saved from Settings
    seed_path: Path = ROOT / "deel_signal" / "data" / "demo_seed.json"

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    apollo_api_key: SecretStr | None = None
    hunter_api_key: SecretStr | None = None
    pdl_api_key: SecretStr | None = None

    # Sent in the crawler User-Agent so site owners can reach us. Set it in .env.
    crawler_contact_email: str = ""
    crawl_max_pages: int = 15
    crawl_seconds_per_request: float = 2.0
    max_concurrent_domains: int = 5
    retention_days: int = 90
    demo_stage_latency: float = 0.6  # seconds per stage when replaying a fictional .example domain

    @property
    def user_agent(self) -> str:
        return f"{CRAWLER_TOKEN}/0.1 (+mailto:{self.crawler_contact_email})"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def configure_logging(level: int = logging.INFO) -> None:
    """JSON logs; enrichment jobs bind a request_id via structlog.contextvars."""
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
    )
