"""Transparent weighted scoring. Every point awarded comes with a plain-English reason."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pycountry
import yaml
from pydantic import BaseModel

from deel_signal.core.models import Company, Contact, Persona, Seniority, SignalType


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


class ScoringConfig(BaseModel):
    icp: IcpConfig
    intent: dict[SignalType, IntentRule]
    high_intent_threshold: float
    contact: ContactConfig


class Score(NamedTuple):
    icp: float
    intent: float
    total: float
    reasons: list[str]


ICP_MAX = INTENT_MAX = 50.0


def load_config(path: Path) -> ScoringConfig:
    return ScoringConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def country_name(code: str) -> str:
    c = pycountry.countries.get(alpha_2=code)
    return getattr(c, "common_name", None) or (c.name if c else code)


def country_list(codes: list[str], limit: int = 3) -> str:
    names = [country_name(c) for c in codes]
    return ", ".join(names[:limit]) + (", ..." if len(names) > limit else "")


def score_company(c: Company, cfg: ScoringConfig, now: datetime) -> Score:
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
    best: dict[str, tuple[float, str]] = {}
    for s in c.signals:
        rule = cfg.intent.get(s.type)
        if rule is None or rule.points <= 0:
            continue
        days = max(0, (now - s.detected_at).days)
        pts = rule.points * math.exp(-days / rule.decay_days)
        if pts > best.get(s.type, (0.0, ""))[0]:
            best[s.type] = (pts, f"{s.description}, {days} days ago (+{pts:.0f})")
    intent_reasons = [r for _, r in sorted(best.values(), reverse=True)]
    intent = min(INTENT_MAX, sum(p for p, _ in best.values()))

    icp = min(ICP_MAX, icp)
    return Score(round(icp, 1), round(intent, 1), round(icp + intent, 1),
                 lead + intent_reasons + fit)


def apply_score(c: Company, cfg: ScoringConfig, now: datetime) -> Company:
    s = score_company(c, cfg, now)
    return c.model_copy(update={"icp_score": s.icp, "intent_score": s.intent,
                                "total_score": s.total, "score_explanation": s.reasons})


def why_now(c: Company, n: int = 3) -> str:
    """The top n reasons as one sentence chain, without the point suffixes."""
    why = ". ".join(r.rsplit(" (+", 1)[0] for r in c.score_explanation[:n])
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
    verification = 1.0 if p.work_email and p.work_email.verified else (
        0.8 if p.work_email else 0.6)
    return round(100 * persona * k.seniority.get(p.seniority, 0.5) * completeness
                 * verification, 1)
