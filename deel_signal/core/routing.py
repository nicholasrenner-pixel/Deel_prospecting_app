"""Which Deel product to lead with and which to expand into, from the account's own signals.

Deterministic: an account always routes the same way, and every product comes with the
signals behind it. Weights are the signals' decayed intent points, so routing follows the score.
"""

from __future__ import annotations

from pydantic import BaseModel

from deel_signal.core.facts import ProductKey, product
from deel_signal.core.models import Company, RedFlag, SignalType

STRUCTURAL = 10.0  # weight for facts that don't decay: an entity gap, offices in many countries
PAYROLL_MIN_OFFICES = 3
# Competitors whose main product is employing people abroad, and those that pay contractors.
EOR_VENDORS = {"remote", "oyster", "papaya global", "g-p", "globalization partners",
               "multiplier", "rippling", "velocity global", "omnipresent"}
PAYOUT_VENDORS = {"wise", "paypal", "gusto", "payoneer"}


class Routing(BaseModel):
    primary: ProductKey
    secondary: list[ProductKey] = []
    reasons: dict[ProductKey, list[str]] = {}

    def headline(self) -> str:
        """'Lead with EOR, expand with Contractor of Record and Deel HR'."""
        lead = f"Lead with {product(self.primary).name}"
        if not self.secondary:
            return lead
        names = [product(k).name for k in self.secondary]
        rest = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
        return f"{lead}, expand with {rest}"


def entity_gap(c: Company) -> list[str]:
    """Countries with open roles and no office or HQ, most roles first."""
    entity = set(c.office_countries) | ({c.hq_country} if c.hq_country else set())
    return sorted((k for k in c.open_roles_by_country if k not in entity),
                  key=lambda k: -c.open_roles_by_country[k])


def route(c: Company, points: dict[SignalType, float], red_flags: list[RedFlag],
          max_secondary: int = 2) -> Routing:
    """points: each signal type's decayed intent points, as the score counted them."""
    from deel_signal.core.scoring import country_list  # scoring imports this module

    weight: dict[ProductKey, float] = {}
    why: dict[ProductKey, list[str]] = {}

    def add(key: ProductKey, w: float, reason: str) -> None:
        if w > 0:
            weight[key] = weight.get(key, 0.0) + w
            why.setdefault(key, []).append(reason)

    newest = {s.type: s for s in sorted(c.signals, key=lambda s: s.detected_at)}

    def said(t: SignalType) -> str:
        return newest[t].description if t in newest else ""

    if gap := entity_gap(c):
        add("eor", STRUCTURAL, f"Hiring in {country_list(gap)} with no local entity")
    add("eor", points.get("new_country", 0.0), said("new_country"))
    add("eor", points.get("funding", 0.0) / 2, f"{said('funding')}: budget for new hires")
    add("contractors", points.get("contractor_heavy", 0.0), said("contractor_heavy"))
    add("contractor_of_record", points.get("contractor_heavy", 0.0) * 0.8,
        f"{said('contractor_heavy')}: misclassification risk grows with long-term contractors")
    add("contractor_of_record", points.get("compliance_event", 0.0), said("compliance_event"))
    add("hr", points.get("hr_leader_hired", 0.0), f"{said('hr_leader_hired')}: a new people "
        "leader usually reviews the HR stack")
    add("hr", points.get("headcount_growth", 0.0) / 2, said("headcount_growth"))
    if len(c.office_countries) >= PAYROLL_MIN_OFFICES:
        add("payroll", STRUCTURAL, f"Runs its own offices in {len(c.office_countries)} countries "
            f"({country_list(c.office_countries)}), each with its own payroll")
    if (vendor := (c.competitor_in_use or "").strip()) and (w := points.get(
            "competitor_detected", 0.0)):
        key: ProductKey = "contractors" if vendor.lower() in PAYOUT_VENDORS else "eor"
        add(key, w, f"Uses {vendor}: a switch or consolidation conversation")
    if "hiring_freeze" in red_flags:
        add("contractors", STRUCTURAL / 2, "Hiring freeze: converting contractors and the cost "
            "of each hire matter more than new headcount")

    if not weight:
        return Routing(primary="eor", reasons={"eor": [
            "No signal points to a specific product yet. EOR is the usual first conversation "
            "for a company hiring abroad."]})
    ranked = sorted(weight, key=lambda k: -weight[k])
    return Routing(primary=ranked[0], secondary=ranked[1:1 + max_secondary],
                   reasons={k: why[k] for k in ranked[:1 + max_secondary]})
