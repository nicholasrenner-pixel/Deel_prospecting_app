"""The Styleguide page, the Pipeline's Red Hot strip, heat map and activity, and Ctrl+K search."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from deel_signal.core import db
from deel_signal.core.config import get_settings

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def test_styleguide_renders(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/styleguide.py")
    at.run()
    assert not at.exception
    assert [s.value for s in at.subheader][:3] == ["Temperature", "HOT account card", "Loaders"]
    at.button[1].click().run()  # "Type out a draft" (button 0 is the sidebar search)
    assert not at.exception


def test_pipeline_has_red_hot_heat_map_and_activity(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    heads = [s.value for s in at.subheader]
    hot = [c for c in db.list_companies(market_only=True) if c.temperature == "HOT"]
    assert (":material/local_fire_department: Red Hot" in heads) == bool(hot)
    assert {"Heat map", "Recent activity"} <= set(heads)
    assert at.selectbox(key="heat_jump").options  # keyboard route into every account


def test_search_opens_and_jumps_to_an_account(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.sidebar.button[0].click().run()
    assert not at.exception
    box = next(b for b in at.selectbox if b.options and b.options[0].startswith("Page: "))
    label = next(o for o in box.options if o.startswith(f"Account: {c.name}"))
    box.set_value(label).run()
    assert not at.exception
    assert at.title[0].value == c.name


def test_public_demo_seeds_an_empty_database(tmp_db: Path, monkeypatch: pytest.MonkeyPatch
                                             ) -> None:
    monkeypatch.setenv("PUBLIC_DEMO", "true")
    get_settings.cache_clear()
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert len(db.list_companies()) == 25
