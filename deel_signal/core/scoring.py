"""Transparent weighted scoring. Every point awarded comes with a plain-English reason."""

from __future__ import annotations

import math
import re
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pycountry
from pydantic import BaseModel, Field

from deel_signal.core import db
from deel_signal.core.config import get_settings, load_layered, read_yaml, save_layer
from deel_signal.core.models import (
    AccountState,
    Company,
    Contact,
    DqReason,
    Persona,
    RedFlag,
    Seniority,
    Signal,
    SignalType,
    Temperature,
    utcnow,
)
from deel_signal.core.routing import route

# Choices for the ICP search and the target-industry picker. Free text is still accepted.
INDUSTRIES = (
    "AI", "Adtech", "Aerospace & defense", "Agtech", "Automotive & mobility", "Banking",
    "Biotech", "Climate tech", "Cloud infrastructure", "Construction", "Consulting",
    "Consumer apps", "Crypto & Web3", "Cybersecurity", "Data & analytics", "Devtools",
    "E-commerce", "Edtech", "Education", "Energy", "Entertainment", "Fintech",
    "Food & beverage", "Gaming", "Government tech", "HR tech", "Hardware & electronics",
    "Healthcare services", "Healthtech", "Hospitality", "IT services", "Insurance", "Insurtech",
    "Legal services", "Legal tech", "Logistics & supply chain", "Manufacturing", "Marketplaces",
    "Martech", "Media", "Medical devices", "Nonprofit", "Payments", "Pharmaceuticals",
    "Professional services", "Proptech", "Real estate", "Retail", "Robotics", "SaaS",
    "Semiconductors", "Sports & fitness", "Staffing & recruiting", "Telecom",
    "Travel & tourism",
)

SIGNAL_LABELS: dict[SignalType, str] = {
    "new_country": "Hiring with no local entity",
    "funding": "Funding round",
    "hr_leader_hired": "New HR/People leader",
    "competitor_detected": "Competitor in use",
    "contractor_heavy": "Contractor-heavy hiring",
    "compliance_event": "Compliance event",
    "headcount_growth": "Headcount growth",
    "intl_hiring": "International hiring",
    "remote_policy": "Remote-first policy",
    "hiring_freeze": "Layoffs or hiring freeze",
}

RED_FLAG_LABELS: dict[RedFlag, str] = {
    "domestic_only": "Hires only domestically or on-site",
    "hiring_freeze": "Layoffs or hiring freeze",
    "legacy_lock_in": "Locked into a multi-year HR or payroll contract",
}
DQ_REASON_LABELS: dict[DqReason, str] = {
    "no_international_hiring": "No international hiring planned",
    "too_small": "Too small",
    "existing_customer": "Already a Deel customer",
    "competitor_contract": "Signed with a competitor",
    "no_budget": "No budget",
    "bad_data": "Wrong company or bad data",
    "other": "Other",
}


class IcpConfig(BaseModel):
    employee_min: int
    employee_max: int
    employee_points: float
    min_hiring_countries: int
    hiring_countries_points: float
    remote_first_points: float
    industry_points: float
    target_industries: list[str]


class IntentRule(BaseModel):
    points: float
    decay_days: int


class ContactConfig(BaseModel):
    persona_priority: dict[Persona, float]
    founder_large_company_priority: float
    small_company_max: int
    seniority: dict[Seniority, float]


class RedFlagRule(BaseModel):
    points: float = Field(le=0)  # a red flag can only take points away
    decay_days: int | None = None  # for flags detected from dated evidence (layoff news)


DEFAULT_RED_FLAGS: dict[RedFlag, RedFlagRule] = {
    "domestic_only": RedFlagRule(points=-15),
    "hiring_freeze": RedFlagRule(points=-10, decay_days=180),
    "legacy_lock_in": RedFlagRule(points=0),
}


class TemperatureConfig(BaseModel):
    hot: float = 75
    warm: float = 45


class ScoringConfig(BaseModel):
    icp: IcpConfig
    intent: dict[SignalType, IntentRule]
    high_intent_threshold: float
    contact: ContactConfig
    temperature: TemperatureConfig = TemperatureConfig()
    red_flags: dict[RedFlag, RedFlagRule] = Field(
        default_factory=lambda: dict(DEFAULT_RED_FLAGS))


class Score(NamedTuple):
    icp: float
    intent: float
    total: float  # 0-100
    reasons: list[str]
    raw: float  # points before normalizing
    temperature: Temperature
    red_flags: list[RedFlag]  # in effect: set by the rep or detected
    by_type: dict[SignalType, float]  # the decayed intent points each signal type earned


ICP_MAX = INTENT_MAX = 50.0
MAX_POSSIBLE = ICP_MAX + INTENT_MAX


def normalize(raw: float) -> float:
    """raw / MAX_POSSIBLE * 100, rounded half up (74.5 is 75, not Python's 74) and clamped."""
    return float(min(100, max(0, math.floor(raw / MAX_POSSIBLE * 100 + 0.5))))


def temperature(total: float, cfg: ScoringConfig) -> Temperature:
    t = cfg.temperature
    return "HOT" if total >= t.hot else "WARM" if total >= t.warm else "COLD"


def load_config(path: Path) -> ScoringConfig:
    return ScoringConfig.model_validate(read_yaml(path))


def active_config() -> ScoringConfig:
    """Defaults from config/scoring.yaml, with weights saved from the Settings page on top."""
    s = get_settings()
    return load_layered(ScoringConfig, s.scoring_config, s.scoring_override)


def save_override(cfg: ScoringConfig) -> None:
    s = get_settings()
    save_layer(cfg, s.scoring_override, s.scoring_config)


def clear_override() -> None:
    get_settings().scoring_override.unlink(missing_ok=True)


def signal_points(s: Signal, cfg: ScoringConfig, now: datetime) -> float:
    """What a signal is worth today: points * exp(-days_since / decay_days)."""
    rule = cfg.intent.get(s.type)
    if rule is None or rule.points <= 0:
        return 0.0
    return rule.points * math.exp(-max(0, (now - s.detected_at).days) / rule.decay_days)


def split_reason(reason: str) -> tuple[str, float | None]:
    """'Raised a $48M Series B, 47 days ago (+8)' -> ('Raised a $48M Series B, 47 days ago', 8).
    Red flags carry negative points: '... (-10)' -> (..., -10)."""
    m = re.fullmatch(r"(.*) \(([+-]\d+(?:\.\d+)?)\)", reason)
    return (m.group(1), float(m.group(2))) if m else (reason, None)


def country_name(code: str) -> str:
    c = pycountry.countries.get(alpha_2=code)
    return getattr(c, "common_name", None) or (c.name if c else code)


def country_list(codes: list[str], limit: int = 3) -> str:
    names = [country_name(c) for c in codes]
    return ", ".join(names[:limit]) + (", ..." if len(names) > limit else "")


def no_office(n: int) -> str:
    return f"{n} hiring {'country has' if n == 1 else 'countries have'} no local office"


def red_flag_points(c: Company, cfg: ScoringConfig, now: datetime,
                    state: AccountState | None) -> dict[RedFlag, tuple[float, str]]:
    """Each red flag in effect, with its (negative or zero) points and its reason. A flag the
    rep set counts in full; one detected from dated news fades like an intent signal."""
    out: dict[RedFlag, tuple[float, str]] = {}
    for f in state.red_flags if state else []:
        pts = cfg.red_flags[f].points if f in cfg.red_flags else 0.0
        if f == "legacy_lock_in" and state and state.contract_renewal_date:
            vendor = state.locked_vendor or "a multi-year HR or payroll contract"
            out[f] = (pts, f"Locked into {vendor} until {state.contract_renewal_date:%b %d, %Y}: "
                           "nurture until renewal" + (f" ({pts:+.0f})" if pts else ""))
        else:
            out[f] = (pts, f"{RED_FLAG_LABELS[f]}, marked on this account"
                           + (f" ({pts:+.0f})" if pts else ""))
    for s in c.signals:
        if s.type != "hiring_freeze" or "hiring_freeze" in out or s.type not in cfg.red_flags:
            continue
        rule, days = cfg.red_flags[s.type], max(0, (now - s.detected_at).days)
        pts = rule.points * (math.exp(-days / rule.decay_days) if rule.decay_days else 1.0)
        if pts <= -0.5 and pts < out.get("hiring_freeze", (0.0, ""))[0]:
            out["hiring_freeze"] = (pts, f"{s.description}, {days} days ago ({pts:+.0f})")
    return out


def score_company(c: Company, cfg: ScoringConfig, now: datetime,
                  state: AccountState | None = None) -> Score:
    # Reasons read as a story: the hiring footprint, then why-now intent, then the fit facts.
    lead: list[str] = []
    fit: list[str] = []
    icp = 0.0
    k = cfg.icp

    if c.employee_count is not None and k.employee_min <= c.employee_count <= k.employee_max:
        icp += k.employee_points
        fit.append(f"{c.employee_count:,} employees, in the {k.employee_min:,}-"
                       f"{k.employee_max:,} sweet spot (+{k.employee_points:g})")
    countries = sorted(c.open_roles_by_country, key=lambda k: -c.open_roles_by_country[k])
    if len(countries) >= k.min_hiring_countries:
        icp += k.hiring_countries_points
        lead.append(f"Hiring in {len(countries)} countries ({country_list(countries)}) "
                       f"(+{k.hiring_countries_points:g})")
    if any(s.type == "remote_policy" for s in c.signals):
        icp += k.remote_first_points
        fit.append(f"Remote-first language on their site (+{k.remote_first_points:g})")
    targets = {i.lower() for i in k.target_industries}
    if c.industry and c.industry.lower() in targets:
        icp += k.industry_points
        fit.append(f"Target industry: {c.industry} (+{k.industry_points:g})")

    # Intent: strongest decayed signal per type, so ten job posts don't count ten times.
    best: dict[SignalType, tuple[float, str]] = {}
    for s in c.signals:
        pts = signal_points(s, cfg, now)
        days = max(0, (now - s.detected_at).days)
        if pts > best.get(s.type, (0.0, ""))[0]:
            best[s.type] = (pts, f"{s.description}, {days} days ago (+{pts:.0f})")
    intent_reasons = [r for _, r in sorted(best.values(), reverse=True)]
    intent = min(INTENT_MAX, sum(p for p, _ in best.values()))

    icp = min(ICP_MAX, icp)
    flags = red_flag_points(c, cfg, now, state)
    raw = round(icp + intent + sum(p for p, _ in flags.values()), 1)
    total = normalize(raw)
    flag_reasons = [r for _, r in flags.values()]

    positive = any(s.type != "hiring_freeze" for s in c.signals)
    temp: Temperature
    if state and state.dq_reason:
        temp = "DISQUALIFIED"
        flag_reasons.append(f"Disqualified: {DQ_REASON_LABELS[state.dq_reason]}"
                            + (f". {state.dq_note}" if state.dq_note else ""))
    elif "domestic_only" in flags and not positive:
        temp = "DISQUALIFIED"
        flag_reasons.append("Disqualified: domestic-only hiring and no positive signal")
    elif "legacy_lock_in" in flags:
        temp = "NURTURE"
    else:
        temp = temperature(total, cfg)
    return Score(round(icp, 1), round(intent, 1), total, lead + intent_reasons + fit
                 + flag_reasons, raw, temp, sorted(flags),
                 {t: p for t, (p, _) in best.items()})


def apply_score(c: Company, cfg: ScoringConfig, now: datetime,
                state: AccountState | None = None) -> Company:
    s = score_company(c, cfg, now, state)
    r = route(c, s.by_type, s.red_flags)
    return c.model_copy(update={"icp_score": s.icp, "intent_score": s.intent,
                                "total_score": s.total, "raw_score": s.raw,
                                "temperature": s.temperature, "red_flags": s.red_flags,
                                "score_explanation": s.reasons, "primary_product": r.primary,
                                "secondary_products": r.secondary,
                                "routing_reasons": r.reasons})


def why_now(c: Company, n: int = 3) -> str:
    """The top n reasons as one sentence chain, without the point suffixes."""
    why = ". ".join(split_reason(r)[0] for r in c.score_explanation[:n])
    return why or "No ICP fit or buying signals found yet"


def headline(c: Company, n: int = 3) -> str:
    """e.g. 'Score 92/100. Hiring in 6 countries (...). Posted a Head of People role, ...'"""
    return f"Score {c.total_score:.0f}/100. {why_now(c, n)}."


def contact_score(p: Contact, cfg: ScoringConfig, employee_count: int | None) -> float:
    """0-100: persona priority x seniority x data completeness x email verification."""
    k = cfg.contact
    persona = k.persona_priority.get(p.persona, 0.5)
    if p.persona == "Founder/CEO" and (employee_count or 0) >= k.small_company_max:
        persona = k.founder_large_company_priority
    fields = (p.work_email, p.business_phone, p.linkedin_url)
    completeness = 0.5 + 0.5 * sum(f is not None for f in fields) / len(fields)
    email = p.work_email
    status = email and (email.status or ("valid" if email.verified else "risky"))
    verification = {"valid": 1.0, "risky": 0.8, "invalid": 0.4}.get(status or "", 0.6)
    return round(100 * persona * k.seniority.get(p.seniority, 0.5) * completeness
                 * verification, 1)


def rescore_all(cfg: ScoringConfig | None = None, now: datetime | None = None) -> int:
    """Re-score every stored account and contact with the given (default: active) weights."""
    cfg = cfg or active_config()
    now = now or utcnow()
    employees = {}
    companies = db.list_companies()
    states = db.list_states()
    for c in companies:
        db.save_company(apply_score(c, cfg, now, states.get(c.domain)))
        employees[c.id] = c.employee_count
    for p in db.list_contacts():
        p.contact_score = contact_score(p, cfg, employees.get(p.company_id))
        db.save_contact(p)
    return len(companies)
