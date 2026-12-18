"""App settings from environment / .env. One Settings object, read everywhere via get_settings()."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, TypeVar

import structlog
import yaml
from pydantic import BaseModel, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
CRAWLER_TOKEN = "DeelSignalBot"  # the User-agent name robots.txt rules are matched against


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    demo_mode: bool = True
    # A public deployment (Streamlit Community Cloud): reseed the fictional data once a day and
    # show visitors no error details. Leave off on your own machine: reseeding wipes the DB.
    public_demo: bool = False
    db_path: Path = ROOT / "var" / "deel_signal.db"
    scoring_config: Path = ROOT / "config" / "scoring.yaml"  # defaults, committed
    scoring_override: Path = ROOT / "var" / "scoring.yaml"  # weights saved from Settings
    providers_config: Path = ROOT / "config" / "providers.yaml"  # waterfall defaults, committed
    providers_override: Path = ROOT / "var" / "providers.yaml"  # waterfall saved from Settings
    seed_path: Path = ROOT / "deel_signal" / "data" / "demo_seed.json"
    app_override: Path = ROOT / "var" / "app.yaml"  # the demo-mode toggle, saved from Settings

    anthropic_api_key: SecretStr | None = None
    anthropic_model: str = "claude-sonnet-5-5"
    anthropic_effort: Literal["low", "medium", "high"] = "low"  # Anthropic's start for writing
    # A stronger model the web search can consult once for a plan (advisor tool). Empty = off.
    anthropic_advisor_model: str = "claude-opus-5-5"
    apollo_api_key: SecretStr | None = None
    hunter_api_key: SecretStr | None = None
    pdl_api_key: SecretStr | None = None

    # Sent in the crawler User-Agent so site owners can reach us. Set it in .env.
    crawler_contact_email: str = ""
    crawl_max_pages: int = 15
    crawl_seconds_per_request: float = 2.0
    max_concurrent_domains: int = 5
    retention_days: int = 90
    # Prospect only companies headquartered in this country (ISO-2). Empty = every country.
    only_hq_country: str = "US"
    demo_stage_latency: float = 0.6  # seconds per stage when replaying a fictional .example domain

    @property
    def market(self) -> str | None:
        return self.only_hq_country.strip().upper() or None

    def in_market(self, hq_country: str | None) -> bool:
        """Unknown HQ counts as outside a market: "only the US" means a confirmed US HQ."""
        return self.market is None or hq_country == self.market

    @property
    def user_agent(self) -> str:
        return f"{CRAWLER_TOKEN}/0.1 (+mailto:{self.crawler_contact_email})"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.app_override.exists():
        try:
            over = yaml.safe_load(s.app_override.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError:
            structlog.get_logger().warning("override_invalid", path=str(s.app_override))
            over = {}
        if isinstance(over, dict) and isinstance(over.get("demo_mode"), bool):
            s = s.model_copy(update={"demo_mode": over["demo_mode"]})
    return s


def save_demo_mode(on: bool) -> None:
    """The Settings toggle. Overrides DEMO_MODE in .env until var/app.yaml is deleted."""
    path = get_settings().app_override
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Saved from the Data providers page. Delete to use DEMO_MODE from .env.\n"
                    + yaml.safe_dump({"demo_mode": on}), encoding="utf-8")
    get_settings.cache_clear()


M = TypeVar("M", bound=BaseModel)


def read_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


def load_layered(model: type[M], defaults: Path, override: Path) -> M:
    """Committed defaults with the values saved from the Settings page on top. A broken override
    file is logged and ignored, so a bad save can't take the app down."""
    base = read_yaml(defaults)
    if override.exists():
        try:
            return model.model_validate(_merge(base, read_yaml(override)))
        except (ValidationError, yaml.YAMLError):
            structlog.get_logger().warning("override_invalid", path=str(override))
    return model.model_validate(base)


def save_layer(obj: BaseModel, override: Path, defaults: Path) -> None:
    override.parent.mkdir(parents=True, exist_ok=True)
    override.write_text(f"# Saved from the Settings page. Delete this file to go back to the "
                        f"defaults in config/{defaults.name}.\n"
                        + yaml.safe_dump(obj.model_dump(mode="json"), sort_keys=False),
                        encoding="utf-8")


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
