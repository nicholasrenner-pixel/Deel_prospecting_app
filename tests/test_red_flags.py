"""Red flags, NURTURE and DISQUALIFIED, and the rep's actions that set them."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from streamlit.testing.v1 import AppTest

from deel_signal.ai import briefs, sequences
from deel_signal.collectors.base import Article, Findings
from deel_signal.collectors.news import NewsCollector
from deel_signal.core import db, workflow
from deel_signal.core.models import AccountState, Company, Contact, Signal
from deel_signal.core.scoring import load_config, score_company

NOW = datetime(2026, 12, 15, tzinfo=UTC)
CFG = load_config(Path(__file__).parents[1] / "config" / "scoring.yaml")
APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def sig(type_: str, days: int = 0, desc: str = "x") -> Signal:
    return Signal(type=type_, description=desc, evidence_url="https://acme.example/news",
                  detected_at=NOW - timedelta(days=days))


def fit_company(*signals: Signal) -> Company:
    """ICP fit 40 (size, 3 countries, industry), plus whatever signals are given."""
    return Company(name="Acme", domain="acme.example", website="https://acme.example",
                   employee_count=400, industry="SaaS",
                   open_roles_by_country={"GB": 1, "PL": 1, "BR": 1}, signals=list(signals))


def state(**kw: object) -> AccountState:
    return AccountState.model_validate({"domain": "acme.example", **kw})


def test_rep_set_red_flag_takes_its_points_off() -> None:
    c = fit_company(sig("funding"))
    clean = score_company(c, CFG, NOW)
    flagged = score_company(c, CFG, NOW, state(red_flags=["domestic_only"]))
    assert flagged.raw == clean.raw - 15
    assert flagged.reasons[-1] == "Hires only domestically or on-site, marked on this account (-15)"
    assert flagged.red_flags == ["domestic_only"]


def test_layoff_news_is_a_fading_red_flag() -> None:
    fresh = score_company(fit_company(sig("funding"), sig("hiring_freeze", 0, "Layoffs")), CFG, NOW)
    old = score_company(fit_company(sig("funding"), sig("hiring_freeze", 180, "Layoffs")), CFG, NOW)
    clean = score_company(fit_company(sig("funding")), CFG, NOW)
    assert fresh.raw == clean.raw - 10
    assert clean.raw - 10 < old.raw < clean.raw  # one decay period: about -3.7
    assert fresh.red_flags == ["hiring_freeze"]
    assert "Layoffs, 0 days ago (-10)" in fresh.reasons


def test_legacy_lock_in_is_nurture_and_costs_no_points() -> None:
    c = fit_company(sig("funding"), sig("new_country"))
    s = score_company(c, CFG, NOW, state(red_flags=["legacy_lock_in"], locked_vendor="Workday",
                                         contract_renewal_date=date(2027, 9, 1)))
    assert s.temperature == "NURTURE"
    assert s.raw == score_company(c, CFG, NOW).raw
    assert s.reasons[-1] == "Locked into Workday until Sep 01, 2027: nurture until renewal"


def test_disqualified_only_with_a_reason_or_domestic_and_no_positive_signal() -> None:
    hot = fit_company(sig("funding"), sig("new_country"), sig("hr_leader_hired"))
    assert score_company(hot, CFG, NOW, state(red_flags=["domestic_only"])).temperature != \
        "DISQUALIFIED"  # a positive signal keeps it alive
    bare = fit_company()
    assert score_company(bare, CFG, NOW, state(red_flags=["domestic_only"])).temperature == \
        "DISQUALIFIED"
    assert score_company(bare, CFG, NOW, state(red_flags=["hiring_freeze"])).temperature == "COLD"
    dq = state(status="Disqualified", dq_reason="too_small", dq_note="12 people")
    s = score_company(hot, CFG, NOW, dq)
    assert s.temperature == "DISQUALIFIED"
    assert s.reasons[-1] == "Disqualified: Too small. 12 people"


def test_account_state_rules() -> None:
    with pytest.raises(ValidationError, match="renewal date"):
        state(red_flags=["legacy_lock_in"])
    with pytest.raises(ValidationError, match="reason code"):
        state(status="Disqualified")
    with pytest.raises(ValidationError, match="reason code"):
        state(status="Working", dq_reason="no_budget")


def test_lock_in_moves_to_nurture_with_a_renewal_follow_up(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    renewal = datetime.now(UTC).date() + timedelta(days=300)
    out = workflow.set_red_flags(c.domain, ["legacy_lock_in"], renewal, " ADP ")
    assert out and out.temperature == "NURTURE" and out.red_flags == ["legacy_lock_in"]
    assert db.get_state(c.domain).status == "Nurture"
    [task] = db.list_tasks(c.domain)
    assert task.due == renewal - timedelta(days=120)
    assert task.title == f"Reach out before the ADP contract renews on {renewal:%b %d, %Y}"
    workflow.set_red_flags(c.domain, ["legacy_lock_in"], renewal, "ADP")  # no duplicate task
    assert len(db.list_tasks(c.domain)) == 1
    soon = datetime.now(UTC).date() + timedelta(days=30)
    workflow.set_red_flags(c.domain, ["legacy_lock_in"], soon, "ADP")
    assert db.list_tasks(c.domain)[0].due == datetime.now(UTC).date()  # already inside 120 days
    workflow.set_red_flags(c.domain, [])
    assert db.list_tasks(c.domain) == []
    assert [(h.from_status, h.to_status) for h in db.list_status_changes(c.domain)] == \
        [("New", "Nurture")]


def test_lock_in_without_a_date_is_refused_and_nothing_changes(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    with pytest.raises(ValidationError):
        workflow.set_red_flags(c.domain, ["legacy_lock_in"])
    assert db.get_state(c.domain).red_flags == []


def test_disqualify_and_requalify(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    out = workflow.disqualify(c.domain, "existing_customer")
    assert out and out.temperature == "DISQUALIFIED"
    with pytest.raises(ValueError, match="reason code"):
        workflow.set_status(c.domain, "Disqualified")
    back = workflow.set_status(c.domain, "Working")
    assert back and back.temperature != "DISQUALIFIED"
    st = db.get_state(c.domain)
    assert (st.status, st.dq_reason) == ("Working", None)
    assert [h.to_status for h in db.list_status_changes(c.domain)] == ["Disqualified", "Working"]


def test_layoff_news_becomes_a_hiring_freeze_signal() -> None:
    f = Findings(domain="acme.example", website="https://acme.example")
    f.articles = [Article(title="Acme lays off 10% of staff", url="https://news.example/a",
                          published_at=NOW, source="company_feed")]
    NewsCollector._signals(f)
    assert [s.type for s in f.signals] == ["hiring_freeze"]
    assert f.signals[0].description == "Layoffs reported: Acme lays off 10% of staff"


def test_hiring_freeze_changes_the_brief_angle_but_never_opens_a_draft() -> None:
    freeze = sig("hiring_freeze", 3, "Layoffs reported: Acme cuts 10%")
    c = fit_company(sig("contractor_heavy", 1, "Most roles are contracts"), freeze)
    c = c.model_copy(update={"red_flags": ["hiring_freeze"]})
    b = briefs.template_brief(c)
    assert "getting more from today's budget" in b.pain_point.text
    assert b.pain_point.signal_ids == [str(freeze.id)]
    assert all(str(freeze.id) not in w.signal_ids for w in b.why_now)
    person = Contact(company_id=c.id, full_name="Dana Example", title="VP People",
                     persona="CHRO/VP People", seniority="VP")
    seq = sequences.template_sequence(c, person)
    assert "Layoffs" not in seq.email_body and "Layoffs" not in seq.call_opener
    assert not briefs.grounds(fit_company(freeze))


def test_account_page_shows_nurture_and_the_follow_up(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    renewal = datetime.now(UTC).date() + timedelta(days=400)
    workflow.set_red_flags(c.domain, ["legacy_lock_in"], renewal, "Workday")
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = c.domain
    at.run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert ":green-badge[NURTURE]" in text
    assert f"Follow-up due **{renewal - timedelta(days=120):%b %d, %Y}**" in text


def test_account_panel_changes_status_and_disqualifies(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = c.domain
    at.run()
    at.selectbox(key=f"status_{c.domain}").set_value("Working").run()
    assert db.get_state(c.domain).status == "Working"
    at.selectbox(key=f"dq_reason_{c.domain}").set_value("no_budget")
    at.text_input(key=f"dq_note_{c.domain}").input("Budget frozen until Q3")
    at.button(key=f"dq_{c.domain}").click().run()
    assert not at.exception
    st = db.get_state(c.domain)
    assert (st.status, st.dq_reason, st.dq_note) == ("Disqualified", "no_budget",
                                                     "Budget frozen until Q3")
    assert ":gray-badge[DISQUALIFIED] No budget. Budget frozen until Q3" in \
        " ".join(m.value for m in at.markdown)
    at.button(key=f"requalify_{c.domain}").click().run()
    assert db.get_state(c.domain).status == "Working"
