"""Battlecards: sourced competitor claims, Deel's side only from deel_facts, no stray figures."""

import re
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import db
from deel_signal.core.battlecards import battlecards, card_for
from deel_signal.core.facts import deel_facts

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")
FIGURE = re.compile(r"\d")


def test_every_card_is_sourced_or_marked_todo() -> None:
    cards = battlecards()
    assert {"remote", "oyster", "papaya", "g_p", "multiplier", "rippling", "wise_paypal", "gusto",
            "own_entity"} <= set(cards)
    for key, card in cards.items():
        if key == "own_entity":  # an alternative, not a vendor: nothing to quote
            assert card.claim is None and card.todo is None
        elif card.claim is None:
            assert card.todo and card.source_url, key
        else:
            assert card.claim.source_url.host and card.claim.last_verified, key
    assert cards["papaya"].todo and cards["multiplier"].todo  # their sites blocked the check


def test_deel_side_only_references_the_facts_file() -> None:
    facts = deel_facts()
    for key, card in battlecards().items():
        assert set(card.deel_facts) <= set(facts.facts), key
        assert len(card.facts()) == len(card.deel_facts), key  # no unverified fact slips in
        assert card.deel_products, key


def test_questions_and_replies_carry_no_figures() -> None:
    for key, card in battlecards().items():
        for text in [*card.questions, card.objection.they_say, card.objection.you_say]:
            assert not FIGURE.search(text), (key, text)


def test_matching_a_detected_competitor() -> None:
    assert card_for("Oyster") is battlecards()["oyster"]
    assert card_for("Oyster HR") is battlecards()["oyster"]
    assert card_for("Papaya Global") is battlecards()["papaya"]
    assert card_for("Globalization Partners") is battlecards()["g_p"]
    assert card_for("PayPal") is battlecards()["wise_paypal"]
    assert card_for("Velocity Global") is None
    assert card_for("") is None and card_for(None) is None


def test_account_page_shows_the_battlecard(seeded_db: Path) -> None:
    c = next(c for c in db.list_companies() if c.competitor_in_use == "Oyster")
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = c.domain
    at.run()
    assert not at.exception
    assert any(e.label.endswith("Battlecard: Oyster") for e in at.expander)
    text = " ".join(m.value for m in at.markdown)
    assert '"Hire, pay, and care for talent in 180+ countries."' in text
    assert "deel.com/employer-of-record" in text
