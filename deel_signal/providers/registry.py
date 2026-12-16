"""Which providers run for a domain, in waterfall order. A provider without a key is off."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from deel_signal.core.config import Settings, get_settings, load_layered, save_layer
from deel_signal.core.dedupe import is_demo_domain
from deel_signal.core.http import Http
from deel_signal.providers.apollo import Apollo
from deel_signal.providers.base import CompanySearch, ContactProvider
from deel_signal.providers.hunter import Hunter
from deel_signal.providers.mock import COSTS, MockCompanySearch, MockProvider
from deel_signal.providers.pdl import Pdl

ProviderName = Literal["apollo", "pdl", "hunter"]
ADAPTERS: dict[ProviderName, type[Apollo] | type[Pdl] | type[Hunter]] = {
    "apollo": Apollo, "pdl": Pdl, "hunter": Hunter}
ROLES: dict[ProviderName, str] = {
    "apollo": "People search, work emails; company search for ICP filters",
    "pdl": "LinkedIn profiles, mobile and direct phones",
    "hunter": "Work emails found on the web, plus email verification",
}


class ProvidersConfig(BaseModel):
    order: list[ProviderName]
    max_contacts: int = Field(ge=1, le=25)
    thresholds: dict[str, float]


class ProviderStatus(BaseModel):
    name: ProviderName
    label: str
    env_var: str
    enabled: bool
    role: str
    cost: float


def active_providers_config() -> ProvidersConfig:
    s = get_settings()
    return load_layered(ProvidersConfig, s.providers_config, s.providers_override)


def save_providers_config(cfg: ProvidersConfig) -> None:
    s = get_settings()
    save_layer(cfg, s.providers_override, s.providers_config)


def _key(settings: Settings, name: ProviderName) -> str | None:
    secret = getattr(settings, f"{name}_api_key")
    return (secret.get_secret_value().strip() or None) if secret else None


def provider_status(settings: Settings | None = None) -> list[ProviderStatus]:
    s = settings or get_settings()
    return [ProviderStatus(name=n, label=cls.label, env_var=f"{n.upper()}_API_KEY",
                           enabled=_key(s, n) is not None, role=ROLES[n],
                           cost=COSTS[n])
            for n, cls in ADAPTERS.items()]


def providers_for(domain: str, http: Http, order: list[ProviderName],
                  settings: Settings | None = None) -> list[ContactProvider]:
    """Fresh instances per job (each tracks its own spend). Fictional domains only ever get the
    mocks and real domains only the real adapters, so a demo run never spends credits."""
    s = settings or get_settings()
    if is_demo_domain(domain):
        return [MockProvider(n) for n in order] if s.demo_mode else []
    return [ADAPTERS[n](key, http) for n in order if (key := _key(s, n))]


def company_search(http: Http, settings: Settings | None = None) -> CompanySearch | None:
    """Claude's web search with an Anthropic key, else Apollo's database, else the demo mock."""
    s = settings or get_settings()
    if s.anthropic_api_key and s.anthropic_api_key.get_secret_value().strip():
        from deel_signal.ai.company_finder import ClaudeCompanySearch  # imports the AI stack

        return ClaudeCompanySearch()
    if key := _key(s, "apollo"):
        return Apollo(key, http)
    return MockCompanySearch() if s.demo_mode else None
