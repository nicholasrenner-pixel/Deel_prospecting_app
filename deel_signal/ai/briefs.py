"""Account "why now" brief: up to 3 cited reasons, the Deel product that fits, and the pain."""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, Field

from deel_signal.ai.llm import Claim, Task, account_context, grounding_problems
from deel_signal.core.facts import ProductKey, product
from deel_signal.core.models import Company, Signal, SignalType
from deel_signal.core.scoring import country_list

# The product names in config/deel_facts.yaml (tests/test_deel_facts.py keeps them in step).
DeelProduct = Literal["EOR", "Contractor Management", "Contractor of Record", "Deel Payroll",
                      "Deel HR", "Deel Mobility", "Deel IT"]


class Brief(BaseModel):
    why_now: list[Claim] = Field(min_length=1, max_length=3,
                                 description="Up to 3 reasons, strongest first, one per signal")
    product: DeelProduct = Field(description="The one Deel product that fits best")
    product_reason: Claim = Field(description="Why that product fits this account")
    pain_point: Claim = Field(description="The pain the buyer most likely feels")
    not_confirmed: list[str] = Field(
        max_length=3, description="What a rep would want to know that the signals don't show")


def claims(b: Brief) -> list[Claim]:
    return [*b.why_now, b.product_reason, b.pain_point]


def task(c: Company) -> Task[Brief]:
    ctx = account_context(c)
    return Task("brief", c.domain, "brief.v2.jinja", ctx, Brief,
                check=lambda b: grounding_problems(b, claims(b), ctx),
                template_draft=lambda: template_brief(c))


# --- Template draft (no API key) -----------------------------------------------------------------

# Strongest reasons first. Each phrase follows the signal's own description.
WHY: dict[SignalType, str] = {
    "new_country": "they need a way to employ people there before any entity exists",
    "funding": "new money usually means a hiring push",
    "hr_leader_hired": "a new people leader tends to review the HR and payroll stack early",
    "competitor_detected": "they already pay for global employment, so this is a consolidation "
                           "or switch conversation",
    "intl_hiring": "that means contracts, payroll and compliance in several countries at once",
    "contractor_heavy": "misclassification risk grows as contractors become core team members",
    "compliance_event": "compliance is on leadership's mind right now",
    "headcount_growth": "onboarding and payroll are about to get busier",
    "remote_policy": "they hire wherever the talent is, not where their offices are",
}


# Signals a draft may open with. Layoff news is a red flag: it shapes the angle, never the hook.
POSITIVE: list[SignalType] = [t for t in get_args(SignalType) if t != "hiring_freeze"]


def grounds(c: Company) -> bool:
    """Whether there's a positive signal to ground a draft on."""
    return any(s.type in POSITIVE for s in c.signals)


def seen(s: Signal) -> str:
    """'I saw this on lumorapay.example: Raised a $48M Series B.' Descriptions keep their case:
    many start with a name ("Remote referenced in job posts")."""
    return f"I saw this on {s.evidence_url.host}: {s.description}."


def strongest(c: Company, types: list[SignalType]) -> list[Signal]:
    """The newest signal of each listed type, in the order of the list."""
    newest = {s.type: s for s in sorted(c.signals, key=lambda s: s.detected_at)}
    return [newest[t] for t in types if t in newest]


def template_brief(c: Company) -> Brief:
    top = strongest(c, list(WHY))[:3]
    why = [Claim(text=f"{s.description}: {WHY[s.type]}.", signal_ids=[str(s.id)]) for s in top]
    by_type = {s.type: s for s in strongest(c, list(WHY))}
    entity = set(c.office_countries) | ({c.hq_country} if c.hq_country else set())
    gap = [k for k in c.open_roles_by_country if k not in entity]
    key: ProductKey
    if s := by_type.get("new_country") or by_type.get("competitor_detected"):
        key = "eor"
        where = country_list(gap) if gap else "new countries"
        fit = f"they're hiring in {where}, where they have no entity."
        pain = ("Every new country means waiting for an entity or improvising a workaround "
                "before an offer can go out.")
    elif s := by_type.get("contractor_heavy") or by_type.get("compliance_event"):
        key = "contractors"
        fit = "they hire contractors in several countries, each with its own contract and payout."
        pain = ("Contractor paperwork and payments are spread across tools, with "
                "misclassification risk.")
    elif s := by_type.get("hr_leader_hired"):
        key = "hr"
        fit = "a new people leader usually wants one system of record across countries."
        pain = "People data lives in different tools per country, so simple reports take days."
    else:
        s = top[0]
        key = "payroll"
        fit = "every country they employ in has its own payroll to run."
        pain = "Each country has its own payroll provider, calendar and reconciliation."
    pain_signal = s
    if "hiring_freeze" in c.red_flags:  # the cost angle, instead of new headcount
        pain = ("With hiring frozen, the question is getting more from today's budget: "
                "converting long-term contractors, and what each hire costs by country.")
        pain_signal = next((x for x in c.signals if x.type == "hiring_freeze"), s)
    p = product(key)
    reason = f"{p.name} fits: {fit}"
    gaps = [g for g, known in [
        ("Which tool, if any, they use for international hires today", c.competitor_in_use),
        ("How they pay contractors today", "contractor_heavy" in by_type),
        ("Who owns global hiring decisions", "hr_leader_hired" in by_type),
    ] if not known]
    return Brief(why_now=why, product=p.name,  # pydantic checks it is a DeelProduct
                 product_reason=Claim(text=reason, signal_ids=[str(s.id)]),
                 pain_point=Claim(text=pain, signal_ids=[str(pain_signal.id)]),
                 not_confirmed=gaps)
