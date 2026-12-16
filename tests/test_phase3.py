"""Scoring overrides, bulk re-scoring, and the Account detail and Scoring settings pages."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.scoring import (
    active_config,
    clear_override,
    load_config,
    rescore_all,
    save_override,
    split_reason,
)

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def test_split_reason() -> None:
    assert split_reason("Raised a $48M Series B, 47 days ago (+8)") == (
        "Raised a $48M Series B, 47 days ago", 8.0)
    assert split_reason("Remote-first (+7.5)") == ("Remote-first", 7.5)
    assert split_reason("No points here") == ("No points here", None)


def test_override_round_trip_and_bad_file(tmp_db: Path) -> None:
    defaults = load_config(get_settings().scoring_config)
    assert active_config() == defaults
    cfg = defaults.model_copy(deep=True)
    cfg.intent["funding"].points = 25
    save_override(cfg)
    assert active_config().intent["funding"].points == 25
    get_settings().scoring_override.write_text("intent: {funding: {points: lots}}",
                                               encoding="utf-8")
    assert active_config() == defaults  # a broken override falls back instead of crashing
    clear_override()
    assert not get_settings().scoring_override.exists()


def test_rescore_all_moves_the_ranking(seeded_db: Path) -> None:
    before = {c.domain: c.total_score for c in db.list_companies()}
    cfg = active_config().model_copy(deep=True)
    for rule in cfg.intent.values():
        rule.points = 0
    assert rescore_all(cfg) == len(before)
    after = db.list_companies()
    assert all(c.intent_score == 0 for c in after)
    assert any(c.total_score < before[c.domain] for c in after)


def test_account_page_from_query_param(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = "tidewellhealth.example"  # what Home's Open button sends
    at.run()
    assert not at.exception
    assert at.title[0].value == "Tidewell Health"
    assert at.selectbox(key="account").value == "tidewellhealth.example"
    assert at.subheader[0].value == "Why this score"
    assert any("no local entity" in c.value for c in at.caption)


def test_settings_preview_then_save_and_reset(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("app_pages/settings.py").run()
    assert not at.exception
    save = at.button[0]
    assert save.label == "Save weights" and save.disabled

    stored = {c.domain: c.total_score for c in db.list_companies()}
    at.slider(key="w_pts_new_country").set_value(0).run()
    assert any(m.label == "Accounts that moved" and int(m.value) > 0 for m in at.metric)
    assert stored == {c.domain: c.total_score for c in db.list_companies()}  # preview only

    at.button[0].click().run()
    assert active_config().intent["new_country"].points == 0
    assert any(c.total_score != stored[c.domain] for c in db.list_companies())
    assert any(a.action == "scoring_saved" for a in db.list_audit())

    at.button[2].click().run()  # reset to defaults
    assert not get_settings().scoring_override.exists()
    assert at.slider(key="w_pts_new_country").value == 15
    assert {c.domain: c.total_score for c in db.list_companies()} == stored


def test_home_open_button_goes_to_account(seeded_db: Path) -> None:
    from streamlit.typing import ButtonColumnClickState

    at = AppTest.from_file(APP, default_timeout=30).run()
    # AppTest can't click a cell button, so set the state a click on row 3 produces.
    at.session_state["open_account"] = ButtonColumnClickState({"row": 2, "label": "Open"})
    at.run()
    third = db.list_companies()[2]
    assert at.title[0].value == third.name
    assert at.query_params["account"] == third.domain
