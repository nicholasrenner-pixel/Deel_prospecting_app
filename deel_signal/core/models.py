"""Domain models (Pydantic v2) and their SQLite rows.

Pydantic models are the source of truth. Company/Contact/Job rows store the full model as a JSON
document next to a few indexed columns, so adding a field never needs a schema migration.
shortcut: no SQL filtering on nested fields; normalize the tables when moving to Postgres.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, HttpUrl, computed_field, model_validator
from sqlalchemy import JSON, Column
from sqlmodel import Field as SQLField
from sqlmodel import SQLModel

from deel_signal.core.facts import ProductKey

Persona = Literal[
    "CHRO/VP People", "People Ops", "Talent/Recruiting", "CFO/Finance", "Founder/CEO", "IT"
]
Seniority = Literal["C-level", "VP", "Director", "Manager", "IC"]
RegionRule = Literal["GDPR", "UK_GDPR", "CCPA", "CASL", "LGPD", "other"]
SignalType = Literal[
    "intl_hiring",
    "funding",
    "new_country",
    "remote_policy",
    "hr_leader_hired",
    "headcount_growth",
    "competitor_detected",
    "contractor_heavy",
    "compliance_event",
    "hiring_freeze",  # a red flag: layoffs or a hiring freeze in the news
]
RedFlag = Literal["domestic_only", "hiring_freeze", "legacy_lock_in"]
DqReason = Literal["no_international_hiring", "too_small", "existing_customer",
                   "competitor_contract", "no_budget", "bad_data", "other"]
AccountStatus = Literal["New", "Contacted", "Working", "Meeting booked", "Nurture",
                        "Disqualified"]
TaskKind = Literal["renewal_follow_up", "cadence_step"]
TouchChannel = Literal["call", "email", "linkedin"]
# Call outcomes, then email and LinkedIn ones. "conversation" means a real talk with the person.
Outcome = Literal["no_answer", "voicemail", "gatekeeper", "conversation", "meeting_booked",
                  "not_interested", "sent", "replied", "bounced"]
Temperature = Literal["HOT", "WARM", "COLD", "NURTURE", "DISQUALIFIED"]
JobStatus = Literal["queued", "running", "done", "partial", "failed"]
VerifyStatus = Literal["valid", "risky", "invalid"]


def utcnow() -> datetime:
    return datetime.now(UTC)


class FieldValue(BaseModel):
    """One data point plus where it came from, when, and how sure we are."""

    value: str
    source: str  # "apollo", "hunter", "company_website", "greenhouse_api", "mock_apollo", ...
    source_url: HttpUrl | None = None
    retrieved_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    verified: bool = False
    verification_method: str | None = None  # "mx_check", "provider_verified", "e164", "manual"
    status: VerifyStatus | None = None  # verification verdict for emails and phones
    label: str | None = None  # phone line type as the provider labels it: direct_dial/office/mobile


class Signal(BaseModel):
    """A dated, evidenced buying signal.

    Points and decay live in config/scoring.yaml (keyed by type), not on the signal, so the
    Settings sliders retune every signal live instead of leaving stale per-signal copies.
    """

    id: UUID = Field(default_factory=uuid4)  # cited by AI briefs as signal_id
    type: SignalType
    description: str
    evidence_url: HttpUrl
    detected_at: datetime
    countries: list[str] = []  # ISO-3166 alpha-2, for country-specific signals


class Company(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    name: str
    domain: str  # canonical registrable domain, see core.dedupe.canonical_domain
    website: HttpUrl
    logo_url: str | None = None  # from the company's own schema.org data; loaded from their site
    linkedin_company_url: FieldValue | None = None
    hq_country: str | None = None  # ISO-3166 alpha-2
    hq_state: str | None = None  # US state code (CA, NY...) when the HQ is in the US
    office_countries: list[str] = []  # countries with a known office/entity (incl. HQ)
    employee_count: int | None = None
    industry: str | None = None
    funding_stage: str | None = None
    last_funding_date: date | None = None
    open_roles_by_country: dict[str, int] = {}
    detected_hr_stack: list[str] = []  # e.g. ["Rippling", "Greenhouse", "BambooHR"]
    competitor_in_use: str | None = None  # Remote, Rippling, Oyster, Papaya Global, ...
    icp_score: float = 0.0
    intent_score: float = 0.0
    total_score: float = 0.0  # 0-100: raw_score / maximum * 100, rounded and clamped
    raw_score: float = 0.0  # ICP + intent points before normalizing
    temperature: Temperature = "COLD"
    red_flags: list[RedFlag] = []  # in effect at the last scoring: set by the rep or detected
    score_explanation: list[str] = []
    # Product routing at the last scoring (core.routing): lead with one, expand into the others.
    primary_product: ProductKey | None = None
    secondary_products: list[ProductKey] = []
    routing_reasons: dict[ProductKey, list[str]] = {}
    signals: list[Signal] = []

    @computed_field  # type: ignore[prop-decorator]
    @property
    def countries_with_open_roles(self) -> list[str]:
        return sorted(self.open_roles_by_country)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def employee_count_band(self) -> str | None:
        if self.employee_count is None:
            return None
        for upper, band in ((10, "1-10"), (50, "11-50"), (200, "51-200"), (500, "201-500"),
                            (1000, "501-1,000"), (5000, "1,001-5,000")):
            if self.employee_count <= upper:
                return band
        return "5,000+"


class Contact(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    company_id: UUID
    full_name: str
    title: str
    persona: Persona
    seniority: Seniority
    work_email: FieldValue | None = None
    business_phone: FieldValue | None = None
    linkedin_url: FieldValue | None = None
    listed_on: FieldValue | None = None  # the company's own page that names them (team, about)
    location_country: str | None = None  # ISO-3166 alpha-2
    region_rule: RegionRule = "other"
    lawful_basis: str | None = None  # legitimate-interest note for GDPR / UK GDPR contacts
    contact_score: float = 0.0
    do_not_contact: bool = False  # set from the suppression list; blocks drafts and exports
    collected_at: datetime = Field(default_factory=utcnow)  # first stored; retention fallback
    # Values that lost a merge (lower confidence, other provider), kept per field for audit.
    field_history: dict[str, list[FieldValue]] = {}


class Handoff(BaseModel):
    """What the AE needs from a booked meeting. Status can't become "Meeting booked" until every
    required field is filled (core.workflow enforces it)."""

    pain: str = ""
    impact: str = ""
    current_process: str = ""  # the vendor, or how they do it today
    timeline: str = ""
    decision_process: str = ""
    stakeholders: str = ""
    next_step: date | None = None

    def missing(self) -> list[str]:
        return [k for k in HANDOFF_REQUIRED if not getattr(self, k)]

    def completeness(self) -> float:
        return 1 - len(self.missing()) / len(HANDOFF_REQUIRED)


HANDOFF_REQUIRED = ("pain", "impact", "current_process", "timeline", "decision_process",
                    "next_step")


class AccountState(BaseModel):
    """What the rep knows and decides about an account. Kept apart from Company, which
    discovery rebuilds from public data on every run."""

    domain: str
    status: AccountStatus = "New"
    owner: str = ""
    red_flags: list[RedFlag] = []  # set by the rep; hiring_freeze is also detected from news
    contract_renewal_date: date | None = None  # required with legacy_lock_in
    locked_vendor: str = ""  # who they're locked in with, e.g. "Workday"
    dq_reason: DqReason | None = None  # set exactly when status is Disqualified
    dq_note: str = ""
    notes: str = Field(default="", max_length=5000)  # the rep's research notes
    handoff: Handoff = Field(default_factory=Handoff)
    updated_at: datetime = Field(default_factory=utcnow)

    @model_validator(mode="after")
    def _consistent(self) -> AccountState:
        if "legacy_lock_in" in self.red_flags and self.contract_renewal_date is None:
            raise ValueError("A legacy lock-in needs the contract renewal date.")
        if (self.status == "Disqualified") != (self.dq_reason is not None):
            raise ValueError("Disqualified needs a reason code, and only Disqualified has one.")
        return self


class Task(BaseModel):
    """A follow-up the app created for the rep, e.g. 120 days before a contract renews."""

    id: UUID = Field(default_factory=uuid4)
    domain: str
    kind: TaskKind
    title: str
    due: date
    created_at: datetime = Field(default_factory=utcnow)
    done_at: datetime | None = None
    contact_id: UUID | None = None  # cadence steps: who to touch
    step: int | None = None  # cadence steps: which one
    channel: TouchChannel | None = None


class Touch(BaseModel):
    """One logged call, email or LinkedIn touch. The app records it; it never sends anything."""

    id: UUID = Field(default_factory=uuid4)
    domain: str
    contact_id: UUID | None = None  # None after the person is erased; the count stays
    channel: TouchChannel
    step: int = Field(ge=1)
    outcome: Outcome
    note: str = Field(default="", max_length=500)
    at: datetime = Field(default_factory=utcnow)


class EnrichmentJob(BaseModel):
    id: UUID = Field(default_factory=uuid4)
    company_id: UUID | None = None
    domain: str
    status: JobStatus = "queued"
    stages: dict[str, str] = {}  # stage name -> "pending" | "running" | "done" | "skipped" | error
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    errors: list[str] = []
    cost_usd: float = 0.0


class Sequence(BaseModel):
    """3-touch outreach for one contact. Drafted by the AI layer, never sent by the app."""

    id: UUID = Field(default_factory=uuid4)
    contact_id: UUID
    email_subject: str
    email_body: str
    call_opener: str
    voicemail: str
    linkedin_note: str = Field(max_length=300)
    signal_ids: list[UUID] = []
    written_by: str = "template"  # the Claude model that drafted it, or "template"
    edited: bool = False  # True once the rep saves their own edits
    created_at: datetime = Field(default_factory=utcnow)


# --- SQLite rows -------------------------------------------------------------------------------


class CompanyRow(SQLModel, table=True):
    id: str = SQLField(primary_key=True)
    domain: str = SQLField(index=True, unique=True)
    total_score: float = SQLField(index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class ContactRow(SQLModel, table=True):
    id: str = SQLField(primary_key=True)
    company_id: str = SQLField(index=True)
    email: str | None = SQLField(default=None, index=True)  # for DSR + suppression lookups
    country: str | None = SQLField(default=None, index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class AccountRow(SQLModel, table=True):
    domain: str = SQLField(primary_key=True)
    status: str = SQLField(index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class StatusChangeRow(SQLModel, table=True):
    """Every account status change, for the funnel and the "what books meetings" charts."""

    id: int | None = SQLField(default=None, primary_key=True)
    domain: str = SQLField(index=True)
    from_status: str
    to_status: str
    at: datetime = SQLField(default_factory=utcnow, index=True)


class TouchRow(SQLModel, table=True):
    id: str = SQLField(primary_key=True)
    domain: str = SQLField(index=True)
    contact_id: str | None = SQLField(default=None, index=True)
    at: datetime = SQLField(index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class TaskRow(SQLModel, table=True):
    id: str = SQLField(primary_key=True)
    domain: str = SQLField(index=True)
    due: date = SQLField(index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class JobRow(SQLModel, table=True):
    id: str = SQLField(primary_key=True)
    company_id: str | None = SQLField(default=None, index=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class JobSnapshot(SQLModel, table=True):
    """Open roles per country at one point in time, so posting velocity can be charted."""

    id: int | None = SQLField(default=None, primary_key=True)
    domain: str = SQLField(index=True)
    taken_at: datetime = SQLField(default_factory=utcnow)
    total_roles: int
    by_country: dict[str, int] = SQLField(sa_column=Column(JSON, nullable=False))


class SequenceRow(SQLModel, table=True):
    """The rep's saved version of a contact's sequence: one per contact."""

    contact_id: str = SQLField(primary_key=True)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class AiOutputRow(SQLModel, table=True):
    """A validated Claude answer, keyed by a hash of everything that went into the request."""

    key: str = SQLField(primary_key=True)
    kind: str = SQLField(index=True)  # brief | talk_tracks | sequence
    subject: str = SQLField(index=True)  # company domain, or contact id for sequences (DSR)
    created_at: datetime = SQLField(default_factory=utcnow)
    data: dict[str, Any] = SQLField(sa_column=Column(JSON, nullable=False))


class HttpCacheRow(SQLModel, table=True):
    """Response cache so re-runs are fast and polite. fetched_ts is epoch seconds."""

    url: str = SQLField(primary_key=True)
    fetched_ts: float
    status: int
    content_type: str = ""
    final_url: str = ""
    body: str = ""


class MetaRow(SQLModel, table=True):
    """Small key-value facts about the database itself, e.g. which migrations have run."""

    key: str = SQLField(primary_key=True)
    value: str = ""
    at: datetime = SQLField(default_factory=utcnow)


class AuditLog(SQLModel, table=True):
    """Every fetch, enrichment, export and deletion. Flat, so it is its own model and row."""

    id: int | None = SQLField(default=None, primary_key=True)
    at: datetime = SQLField(default_factory=utcnow, index=True)
    action: str = SQLField(index=True)  # fetch | enrich | export | delete | seed | ...
    source: str
    detail: str = ""
    request_id: str | None = None


class SuppressionEntry(SQLModel, table=True):
    """Global do-not-contact entry, checked before every export."""

    id: int | None = SQLField(default=None, primary_key=True)
    kind: str = SQLField(index=True)  # email | domain | person
    value: str = SQLField(index=True)
    reason: str = ""
    created_at: datetime = SQLField(default_factory=utcnow)
