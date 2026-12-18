"""Activity metrics and conversion groups: counted from touches, never compared under 5."""

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import db, metrics
from deel_signal.core.metrics import Group
from deel_signal.core.models import Company, Contact, Signal, Touch, utcnow

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")
TODAY = date(2026, 12, 17)  # a Thursday


def touch(outcome: str, days_ago: int = 0, channel: str = "call", step: int = 1,
          domain: str = "a.example", contact: Contact | None = None) -> Touch:
    return Touch(domain=domain, contact_id=contact.id if contact else None, channel=channel,
                 step=step, outcome=outcome,  # type: ignore[arg-type]
                 at=datetime(2026, 12, 17, 15, tzinfo=UTC) - timedelta(days=days_ago))


def test_activity_counts_today_this_week_and_rates() -> None:
    ts = [touch("no_answer"), touch("conversation"), touch("meeting_booked", step=3),
          touch("not_interested", days_ago=1), touch("meeting_booked", days_ago=3, step=5),
          touch("meeting_booked", days_ago=5, step=2),  # last Saturday: not this week
          touch("replied", channel="email")]
    a = metrics.activity(ts, TODAY)
    assert (a.dials_today, a.conversations_today, a.meetings_week) == (3, 2, 2)
    assert (a.dials, a.connects, a.meetings) == (6, 5, 3)
    assert a.connect_rate == 5 / 6 and a.meetings_per_100_dials == 50
    assert a.touches_to_meeting == 3
    empty = metrics.activity([], TODAY)
    assert empty.connect_rate is None and empty.touches_to_meeting is None


def test_groups_count_each_account_once_and_split_by_signal() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    def co(i: int, kinds: list[str]) -> Company:
        return Company(name=f"C{i}", domain=f"c{i}.example", website=f"https://c{i}.example",
                       signals=[Signal(type=k, description="x",  # type: ignore[arg-type]
                                       evidence_url=f"https://c{i}.example/", detected_at=now)
                                for k in kinds])
    cs = [co(i, ["funding", "new_country"] if i < 6 else ["funding"]) for i in range(8)]
    ts = [touch("no_answer", domain=c.domain) for c in cs]
    ts += [touch("no_answer", domain="c0.example", step=2),  # a second touch: still one account
           touch("meeting_booked", domain="c0.example", step=3),
           touch("replied", channel="email", domain="c6.example", step=2)]
    groups = {g.label: g for g in metrics.by_signal(cs + [co(9, ["funding"])], ts)}
    assert (groups["Funding round"].n, groups["Funding round"].meetings,
            groups["Funding round"].replies) == (8, 1, 2)  # c9 has no touch: not worked
    assert (groups["Hiring with no local entity"].n,
            groups["Hiring with no local entity"].meetings) == (6, 1)


def test_sentence_never_compares_thin_groups() -> None:
    thin = [Group("A", 4, 4, 4), Group("B", 2, 0, 0)]
    assert "No group has 5" in metrics.sentence(thin, "meeting", "accounts")
    one = [Group("A", 10, 3, 5), Group("B", 4, 4, 4)]
    assert metrics.sentence(one, "meeting", "accounts") == (
        "Only one group has 5 or more worked accounts. A: 30% booked a meeting (3 of 10).")
    two = one + [Group("C", 5, 0, 1)]
    assert metrics.sentence(two, "reply", "people") == (
        "A: 50% replied or talked (5 of 10), the best of 2 groups with 5 or more. "
        "Lowest is C at 20% (1 of 5).")


def test_step_groups_follow_the_cadence() -> None:
    ts = [touch("no_answer", step=1), touch("replied", channel="email", step=2),
          touch("sent", channel="email", step=2), touch("no_answer", step=7)]
    assert [(g.label, g.n, g.replies) for g in metrics.by_step(ts)] == [
        ("Step 1, call", 1, 0), ("Step 2, email", 2, 1), ("Step 6+", 1, 0)]


def test_analytics_page_renders_goals_charts_and_sentences(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/analytics.py")
    at.run()
    assert not at.exception
    a = metrics.activity(db.list_touches(), utcnow().date())
    assert [m.value for m in at.metric][:3] == [
        f"{a.dials_today} of 60", f"{a.conversations_today} of 8", f"{a.meetings_week} of 3"]
    assert len(at.get("plotly_chart")) == 4
    captions = " ".join(x.value for x in at.caption)
    assert "the best of" in captions  # six weeks of seed touches give groups of 5 or more
    at.segmented_control(key="analytics_metric").set_value("reply").run()
    assert not at.exception


def test_analytics_page_without_touches(tmp_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/analytics.py")
    at.run()
    assert not at.exception
    assert any("Log calls in Call mode" in i.value for i in at.info)
