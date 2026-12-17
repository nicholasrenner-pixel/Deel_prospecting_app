from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from deel_signal.core.models import Company, Contact, FieldValue, Signal
from deel_signal.core.scoring import (
    apply_score,
    contact_score,
    headline,
    load_config,
    score_company,
)

NOW = datetime(2026, 12, 15, tzinfo=UTC)
CFG = load_config(Path(__file__).parents[1] / "config" / "scoring.yaml")


def sig(type_: str, days: int, desc: str = "x") -> Signal:
    return Signal(type=type_, description=desc, evidence_url="https://acme.example/careers",
                  detected_at=NOW - timedelta(days=days))


def company(**kw: object) -> Company:
    base: dict[str, object] = dict(name="Acme", domain="acme.example",
                                   website="https://acme.example")
    return Company(**(base | kw))


def test_full_icp_fit() -> None:
    c = company(employee_count=400, industry="fintech",
                open_roles_by_country={"GB": 5, "PL": 2, "BR": 1},
                signals=[sig("remote_policy", 30)])
    s = score_company(c, CFG, NOW)
    assert s.icp == 50
    assert s.intent == 0  # remote_policy carries no intent points
    assert s.reasons[0].startswith("Hiring in 3 countries (United Kingdom, Poland, Brazil)")


def test_no_fit_scores_zero_with_no_reasons() -> None:
    s = score_company(company(employee_count=10), CFG, NOW)
    assert (s.icp, s.intent, s.total, s.raw, s.reasons) == (0, 0, 0, 0, [])
    assert s.temperature == "COLD"
    blank = apply_score(company(), CFG, NOW)
    assert headline(blank) == "Score 0/100. No ICP fit or buying signals found yet."


def test_intent_decays_and_counts_each_type_once() -> None:
    fresh = score_company(company(signals=[sig("funding", 0)]), CFG, NOW)
    old = score_company(company(signals=[sig("funding", 120)]), CFG, NOW)
    assert fresh.intent == 12
    assert old.intent == pytest.approx(12 / 2.718281828, abs=0.1)  # one decay period
    twice = score_company(company(signals=[sig("funding", 0), sig("funding", 120)]), CFG, NOW)
    assert twice.intent == 12  # strongest funding signal only


def test_intent_capped_at_50() -> None:
    types = ["new_country", "funding", "hr_leader_hired", "competitor_detected",
             "contractor_heavy", "compliance_event", "headcount_growth"]  # 60 points fresh
    s = score_company(company(signals=[sig(t, 0) for t in types]), CFG, NOW)
    assert s.intent == 50


def test_reasons_lead_with_hiring_then_intent_then_fit() -> None:
    c = company(employee_count=400, open_roles_by_country={"GB": 1, "PL": 1, "BR": 1},
                signals=[sig("funding", 47, "Raised a $48M Series B")])
    r = score_company(c, CFG, NOW).reasons
    assert r[0].startswith("Hiring in 3 countries")
    assert r[1] == "Raised a $48M Series B, 47 days ago (+8)"
    assert r[2].startswith("400 employees")


def test_contact_score_prefers_verified_senior_buyers() -> None:
    fv = FieldValue(value="a@acme.example", source="mock", retrieved_at=NOW, confidence=0.9,
                    verified=True)
    cid = company().id
    chro = Contact(company_id=cid, full_name="A", title="CPO", persona="CHRO/VP People",
                   seniority="C-level", work_email=fv, business_phone=fv, linkedin_url=fv)
    recruiter = Contact(company_id=cid, full_name="B", title="Recruiter",
                        persona="Talent/Recruiting", seniority="IC")
    assert contact_score(chro, CFG, 400) == 100
    assert contact_score(recruiter, CFG, 400) < 20
    founder = Contact(company_id=cid, full_name="C", title="CEO", persona="Founder/CEO",
                      seniority="C-level", work_email=fv, business_phone=fv, linkedin_url=fv)
    assert contact_score(founder, CFG, 20) > contact_score(founder, CFG, 400)


def test_normalize_rounds_half_up_and_clamps() -> None:
    from deel_signal.core.scoring import normalize
    assert normalize(74.5) == 75  # Python's round() would give 74 and drop a HOT account
    assert normalize(74.4) == 74
    assert normalize(-12) == 0
    assert normalize(130) == 100


def test_temperature_thresholds() -> None:
    from deel_signal.core.scoring import temperature
    assert [temperature(t, CFG) for t in (100, 75, 74, 45, 44, 0)] == \
        ["HOT", "HOT", "WARM", "WARM", "COLD", "COLD"]
