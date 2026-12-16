"""The licensed contact-data provider interface.

Every adapter returns RawContacts whose fields carry their own provenance (source, when, how sure,
the provider's own verdict and phone label). The compliance rules are enforced here, once, for
every provider: only work emails at the company's own domain survive, and LinkedIn values are
recorded as links, never fetched.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, model_validator

from deel_signal.core.http import Response
from deel_signal.core.models import FieldValue, Seniority, VerifyStatus, utcnow


class ProviderError(RuntimeError):
    """A provider failed in a way the waterfall reports and routes around (quota, bad key...)."""


class RawContact(BaseModel):
    full_name: str
    title: str = ""
    domain: str
    location_country: str | None = None  # ISO-3166 alpha-2
    work_email: FieldValue | None = None
    business_phone: FieldValue | None = None
    linkedin_url: FieldValue | None = None
    listed_on: FieldValue | None = None  # the company's own page that names them
    field_history: dict[str, list[FieldValue]] = {}
    refs: dict[str, str] = {}  # provider name -> that provider's id for this person
    seen_by: list[str] = []  # providers that already gave everything they have on this person

    @model_validator(mode="after")
    def _work_email_only(self) -> RawContact:
        """Personal addresses (gmail, a different domain) are never kept, whatever the source."""
        if self.work_email and not is_work_email(self.work_email.value, self.domain):
            self.work_email = None
        return self


def is_work_email(email: str, domain: str) -> bool:
    host = email.rpartition("@")[2].lower()
    return host == domain or host.endswith("." + domain)


def fv(value: str, source: str, confidence: float, *, status: VerifyStatus | None = None,
       label: str | None = None, source_url: str | None = None) -> FieldValue:
    return FieldValue(value=value, source=source, confidence=round(min(1.0, confidence), 2),
                      retrieved_at=utcnow(), status=status, label=label,
                      verified=status == "valid",
                      verification_method="provider_verified" if status else None,
                      source_url=source_url)


class ContactProvider(Protocol):
    name: str  # recorded as the FieldValue source
    label: str  # shown in the UI
    spent: float  # USD spent by this instance; the registry builds one per job

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]: ...

    async def enrich_person(self, raw: RawContact) -> RawContact: ...

    def cost_per_call(self) -> float: ...


@runtime_checkable
class EmailVerifier(Protocol):
    async def verify_email(self, email: str) -> VerifyStatus | None: ...


class IcpFilters(BaseModel):
    employee_min: int = 50
    employee_max: int = 2000
    hq_countries: list[str] = []  # ISO-2
    industries: list[str] = []
    limit: int = 10


class CompanyHit(BaseModel):
    domain: str
    name: str
    employee_count: int | None = None
    industry: str | None = None
    hq_country: str | None = None
    hq_state: str | None = None  # US state code
    source: str
    reason: str = ""  # why it fits, from a web search
    evidence_url: str | None = None


class CompanySearch(Protocol):
    name: str
    label: str
    spent: float  # USD spent by this instance

    async def search_companies(self, filters: IcpFilters) -> list[CompanyHit]: ...


def raise_for_status(r: Response, label: str) -> None:
    """Turn provider error statuses into one readable line for the job log. 404 is the caller's."""
    if r.status < 400 or r.status == 404:
        return
    reason = {401: "rejected the API key", 402: "is out of credits",
              403: "refused the request (rate limit, plan or key scope)",
              429: "quota or rate limit reached"}.get(r.status, f"returned HTTP {r.status}")
    raise ProviderError(f"{label} {reason}")
