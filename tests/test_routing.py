"""Deterministic product routing: lead with one product, expand into others, with reasons."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.ai import briefs
from deel_signal.ai.llm import account_context
from deel_signal.core import db
from deel_signal.core.models import Company, Signal
from deel_signal.core.routing import Routing
from deel_signal.core.scoring import apply_score, load_config

NOW = datetime(2026, 12, 15, tzinfo=UTC)
CFG = load_config(Path(__file__).parents[1] / "config" / "scoring.yaml")
APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def sig(type_: str, desc: str = "x") -> Signal:
    return Signal(type=type_, description=desc, evidence_url="https://acme.example/a",
                  detected_at=NOW - timedelta(days=1))


def routed(**kw: object) -> Company:
    base: dict[str, object] = dict(name="Acme", domain="acme.example",
                                   website="https://acme.example", hq_country="US")
    return apply_score(Company(**(base | kw)), CFG, NOW)


def test_entity_gap_leads_with_eor() -> None:
    c = routed(open_roles_by_country={"US": 4, "BR": 3, "PL": 1},
               signals=[sig("new_country", "Posted roles in Brazil")])
    assert c.primary_product == "eor"
    assert c.routing_reasons["eor"][0] == "Hiring in Brazil, Poland with no local entity"
    assert "Posted roles in Brazil" in c.routing_reasons["eor"]


def test_contractor_signals_route_to_contractors_then_contractor_of_record() -> None:
    c = routed(signals=[sig("contractor_heavy", "Most roles are 1099")])
    assert (c.primary_product, c.secondary_products) == ("contractors", ["contractor_of_record"])
    assert c.routing_reasons["contractor_of_record"] == [
        "Most roles are 1099: misclassification risk grows with long-term contractors"]


def test_offices_competitors_and_freeze() -> None:
    assert routed(signals=[sig("hr_leader_hired", "New CPO")]).primary_product == "hr"
    assert "payroll" in [routed(office_countries=["US", "GB", "DE"]).primary_product]
    gusto = routed(competitor_in_use="Gusto", signals=[sig("competitor_detected")])
    remote = routed(competitor_in_use="Remote", signals=[sig("competitor_detected")])
    assert (gusto.primary_product, remote.primary_product) == ("contractors", "eor")
    freeze = routed(signals=[sig("hiring_freeze", "Layoffs")])
    assert freeze.primary_product == "contractors"


def test_no_signal_defaults_to_eor_and_says_so() -> None:
    c = routed()
    assert c.primary_product == "eor" and c.secondary_products == []
    assert c.routing_reasons["eor"][0].startswith("No signal points to a specific product yet")


def test_headline_reads_like_a_sentence() -> None:
    assert Routing(primary="eor").headline() == "Lead with EOR"
    assert Routing(primary="eor", secondary=["contractor_of_record"]).headline() == \
        "Lead with EOR, expand with Contractor of Record"
    assert Routing(primary="eor", secondary=["hr", "payroll"]).headline() == \
        "Lead with EOR, expand with Deel HR and Deel Payroll"


def test_brief_uses_the_routed_product_and_rejects_another() -> None:
    c = routed(signals=[sig("hr_leader_hired", "Hired a VP People")])
    b = briefs.template_brief(c)
    assert b.product == "Deel HR"
    ctx = account_context(c)
    assert ctx["account"]["lead_product"] == "Deel HR"
    assert briefs.check(b, ctx) == []
    wrong = b.model_copy(update={"product": "EOR"})
    assert briefs.check(wrong, ctx) == ['product is "EOR", but lead_product is "Deel HR". Use it.']


def test_account_page_shows_the_route(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = c.domain
    at.run()
    assert not at.exception
    assert any(s.value.startswith("Lead with ") for s in at.subheader)
