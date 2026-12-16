"""Mock providers for the fictional demo domains, so the waterfall runs with zero API keys.

Each mock plays one real provider's part: apollo finds people with emails and phones, pdl is
strongest on LinkedIn profiles, hunter on verified emails. Values come from the fictional demo
dataset; which provider knows which field, and how sure it is, is a fixed hash of (provider,
person, field), so every run is the same. They refuse any real domain.
"""

from __future__ import annotations

import asyncio
import hashlib
from functools import lru_cache

from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import is_demo_domain, same_person
from deel_signal.core.models import Contact, Seniority, VerifyStatus, utcnow
from deel_signal.enrichment.personas import classify_persona
from deel_signal.providers.base import CompanyHit, IcpFilters, ProviderError, RawContact, fv

# provider -> chance it finds the person, then per field (chance it has it, min conf, max conf)
PROFILES: dict[str, dict[str, tuple[float, float, float]]] = {
    "apollo": {"found": (0.85, 0, 0), "work_email": (0.9, 0.6, 0.9),
               "business_phone": (0.75, 0.6, 0.85), "linkedin_url": (0.6, 0.7, 0.88)},
    "pdl": {"found": (0.7, 0, 0), "work_email": (0.5, 0.5, 0.75),
            "business_phone": (0.6, 0.65, 0.85), "linkedin_url": (0.95, 0.85, 0.97)},
    "hunter": {"found": (0.6, 0, 0), "work_email": (1.0, 0.8, 0.98),
               "business_phone": (0.1, 0.5, 0.6), "linkedin_url": (0.3, 0.6, 0.8)},
}
COSTS = {"apollo": 0.05, "pdl": 0.28, "hunter": 0.03}  # same list-price estimates as the adapters
LABELS = {"apollo": "Apollo", "pdl": "People Data Labs", "hunter": "Hunter"}


def _roll(*parts: str) -> float:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


@lru_cache
def _world() -> tuple[dict[str, list[Contact]], list[CompanyHit]]:
    from deel_signal.seed import load_seed  # seed imports scoring; keep this module light

    seed = load_seed(get_settings().seed_path, utcnow())
    domains = {c.id: c.domain for c in seed.companies}
    people: dict[str, list[Contact]] = {}
    for p in seed.contacts:
        people.setdefault(domains[p.company_id], []).append(p)
    hits = [CompanyHit(domain=c.domain, name=c.name, employee_count=c.employee_count,
                       industry=c.industry, hq_country=c.hq_country, source="mock")
            for c in seed.companies]
    return people, hits


class MockProvider:
    def __init__(self, real: str, latency: float | None = None) -> None:
        if real not in PROFILES:
            raise ValueError(f"no mock for {real}")
        self.real = real
        self.name = f"mock_{real}"
        self.label = f"{LABELS[real]} (mock)"
        self.spent = 0.0
        self._latency = get_settings().demo_stage_latency / 3 if latency is None else latency

    def cost_per_call(self) -> float:
        return COSTS[self.real]

    async def _call(self, domain: str) -> None:
        if not is_demo_domain(domain):
            raise ProviderError(f"{self.label} serves the fictional .example domains only")
        await asyncio.sleep(self._latency)

    def _has(self, person: Contact, field: str) -> tuple[bool, float]:
        chance, lo, hi = PROFILES[self.real][field]
        return (_roll(self.name, str(person.id), field) < chance,
                lo + (hi - lo) * _roll(self.name, str(person.id), field, "conf"))

    def _raw(self, person: Contact, domain: str) -> RawContact:
        raw = RawContact(full_name=person.full_name, title=person.title, domain=domain,
                         location_country=person.location_country, seen_by=[self.name],
                         refs={self.name: str(person.id)})
        for field in ("work_email", "business_phone", "linkedin_url"):
            truth = getattr(person, field)
            has, conf = self._has(person, field)
            if truth is None or not has:
                continue
            status: VerifyStatus | None = None
            if field == "work_email" and self.real != "pdl":
                status = "valid" if conf >= 0.8 else "risky"
            setattr(raw, field, fv(truth.value, self.name, conf, status=status, label=truth.label))
        return raw

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]:
        await self._call(domain)
        wanted = {classify_persona(t) for t in titles}
        found = [p for p in _world()[0].get(domain, []) if p.persona in wanted
                 and self._has(p, "found")[0]][:limit]
        if self.real == "hunter":  # domain search only knows people it has an email for
            found = [p for p in found if p.work_email]
        self.spent += self.cost_per_call() * (len(found) if self.real == "pdl" else 1)
        return [self._raw(p, domain) for p in found]

    async def enrich_person(self, raw: RawContact) -> RawContact:
        await self._call(raw.domain)
        person = next((p for p in _world()[0].get(raw.domain, [])
                       if same_person(p.full_name, raw.full_name)), None)
        if person is None:
            return RawContact(full_name=raw.full_name, domain=raw.domain)
        self.spent += self.cost_per_call()
        return self._raw(person, raw.domain)

    async def verify_email(self, email: str) -> VerifyStatus | None:
        if self.real != "hunter":
            return None
        await self._call(email.rpartition("@")[2])
        self.spent += self.cost_per_call()
        return "valid" if _roll(self.name, email, "verify") < 0.8 else "risky"


class MockCompanySearch:
    """ICP search over the fictional demo companies."""

    name = "mock_apollo"
    label = "Apollo (mock)"
    spent = 0.0

    async def search_companies(self, filters: IcpFilters) -> list[CompanyHit]:
        await asyncio.sleep(get_settings().demo_stage_latency)
        industries = {i.lower() for i in filters.industries}
        return [h for h in _world()[1]
                if h.employee_count is not None
                and filters.employee_min <= h.employee_count <= filters.employee_max
                and (not filters.hq_countries or h.hq_country in filters.hq_countries)
                and (not industries or (h.industry or "").lower() in industries)
                ][: filters.limit]
