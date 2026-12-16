from datetime import UTC, datetime
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.seed import load_seed

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def test_seed_dates_shift_to_now() -> None:
    later = datetime(2027, 6, 1, tzinfo=UTC)
    a = load_seed(get_settings().seed_path, datetime(2026, 12, 15, 12, tzinfo=UTC))
    b = load_seed(get_settings().seed_path, later)
    sa, sb = a.companies[0].signals[0], b.companies[0].signals[0]
    assert (later - sb.detected_at) == (a.anchor - sa.detected_at)


def test_seed_round_trip(seeded_db: Path) -> None:
    companies = db.list_companies()
    contacts = db.list_contacts()
    assert len(companies) == 25
    assert [c.total_score for c in companies] == sorted((c.total_score for c in companies),
                                                        reverse=True)
    assert all(c.domain.endswith(".example") for c in companies)
    assert db.list_contacts(companies[0].id)
    assert all(p.region_rule for p in contacts)
    assert all(p.lawful_basis for p in contacts if p.region_rule in ("GDPR", "UK_GDPR"))
    assert [a.action for a in db.list_audit()] == ["seed"]


def test_home_renders_demo_data(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.warning[0].proto.title == "Demo mode: fictional data"
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Accounts found"] == "25"
    assert len(at.dataframe[0].value) == 10


def test_home_empty_state(tmp_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert "make demo" in at.info[0].value
