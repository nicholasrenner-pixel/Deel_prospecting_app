"""Property-based checks of the score: always 0-100, monotone in good and bad news."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import get_args

from hypothesis import given, settings
from hypothesis import strategies as st

from deel_signal.core.models import AccountState, Company, RedFlag, Signal
from deel_signal.core.scoring import load_config, score_company

NOW = datetime(2026, 12, 15, tzinfo=UTC)
CFG = load_config(Path(__file__).parents[1] / "config" / "scoring.yaml")
POSITIVE = ["new_country", "funding", "hr_leader_hired", "competitor_detected",
            "contractor_heavy", "compliance_event", "headcount_growth", "intl_hiring",
            "remote_policy"]
COUNTRIES = ["US", "GB", "DE", "BR", "PL", "IN", "CA", "MX"]
FLAGS: list[RedFlag] = list(get_args(RedFlag))


def make_signal(type_: str, days: int) -> Signal:
    return Signal(type=type_, description=f"{type_} seen", evidence_url="https://a.example/x",
                  detected_at=NOW - timedelta(days=days))


signal = st.builds(make_signal, st.sampled_from([*POSITIVE, "hiring_freeze"]),
                   st.integers(0, 1500))
positive = st.builds(make_signal, st.sampled_from(POSITIVE), st.integers(0, 1500))
company = st.builds(
    lambda emp, ind, roles, offices, sigs: Company(
        name="Acme", domain="acme.example", website="https://acme.example", hq_country="US",
        employee_count=emp, industry=ind, open_roles_by_country=roles, office_countries=offices,
        signals=sigs),
    st.one_of(st.none(), st.integers(1, 20000)),
    st.one_of(st.none(), st.sampled_from(["SaaS", "Fintech", "Retail", "Mining"])),
    st.dictionaries(st.sampled_from(COUNTRIES), st.integers(1, 50), max_size=6),
    st.lists(st.sampled_from(COUNTRIES), max_size=4, unique=True),
    st.lists(signal, max_size=10),
)


def state_with(flags: list[RedFlag]) -> AccountState:
    return AccountState(domain="acme.example", red_flags=flags,
                        contract_renewal_date=date(2027, 6, 1) if "legacy_lock_in" in flags
                        else None)


flag_sets = st.lists(st.sampled_from(FLAGS), unique=True, max_size=3)


@settings(max_examples=300, deadline=None)
@given(company, flag_sets)
def test_score_is_always_between_0_and_100(c: Company, flags: list[RedFlag]) -> None:
    s = score_company(c, CFG, NOW, state_with(flags))
    assert 0 <= s.total <= 100
    assert s.total == int(s.total)


@settings(max_examples=300, deadline=None)
@given(company, flag_sets, positive)
def test_a_positive_signal_never_lowers_the_score(c: Company, flags: list[RedFlag],
                                                  extra: Signal) -> None:
    st_ = state_with(flags)
    before = score_company(c, CFG, NOW, st_).total
    after = score_company(c.model_copy(update={"signals": [*c.signals, extra]}), CFG, NOW, st_)
    assert after.total >= before


@settings(max_examples=300, deadline=None)
@given(company, flag_sets, st.sampled_from(FLAGS), st.integers(0, 1500))
def test_a_red_flag_never_raises_the_score(c: Company, flags: list[RedFlag], flag: RedFlag,
                                           days: int) -> None:
    before = score_company(c, CFG, NOW, state_with(flags)).total
    rep_set = score_company(c, CFG, NOW, state_with(sorted({*flags, flag}))).total
    news = c.model_copy(update={"signals": [*c.signals, make_signal("hiring_freeze", days)]})
    detected = score_company(news, CFG, NOW, state_with(flags)).total
    assert rep_set <= before and detected <= before


def test_edge_cases() -> None:
    blank = Company(name="A", domain="a.example", website="https://a.example")
    assert score_company(blank, CFG, NOW).total == 0  # no headcount, no data at all
    everything = blank.model_copy(update={
        "employee_count": 400, "industry": "SaaS",
        "open_roles_by_country": {k: 2 for k in COUNTRIES},
        "signals": [make_signal(t, 0) for t in POSITIVE]})
    best = score_company(everything, CFG, NOW)
    assert best.total == 100 and best.temperature == "HOT"
    all_flags = state_with(FLAGS)
    worst = score_company(everything, CFG, NOW, all_flags)
    assert worst.total == 75 and worst.temperature == "NURTURE"  # -15 -10, and lock-in
    flags_only = score_company(blank, CFG, NOW, state_with(["domestic_only", "hiring_freeze"]))
    assert flags_only.total == 0 and flags_only.temperature == "DISQUALIFIED"
