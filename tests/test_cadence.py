"""Cadence scheduling past weekends and holidays, call windows, touches, the handoff gate, DSR."""

from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from deel_signal.core import cadence, compliance, db, workflow
from deel_signal.core.models import Company, Contact, Handoff


def due(start: date, country: str) -> list[date]:
    return [d for _, d in cadence.schedule(start, country)]


def test_schedule_skips_weekends_and_us_holidays() -> None:
    # Thu Dec 24: day 3 is Sat -> Mon 28; day 5 would be Mon 28 too, so Tue 29; day 8 is
    # Thu 31; day 12 is Mon Jan 4 (New Year's Day, Fri Jan 1, is skipped on the way).
    assert due(date(2026, 12, 24), "US") == [date(2026, 12, 28), date(2026, 12, 29),
                                              date(2026, 12, 31), date(2027, 1, 4)]
    # A plain week: Mon Mar 1 -> Wed 3, Fri 5, Mon 8, Fri 12.
    assert due(date(2027, 3, 1), "US") == [date(2027, 3, 3), date(2027, 3, 5),
                                            date(2027, 3, 8), date(2027, 3, 12)]


def test_schedule_uses_the_prospects_country_holidays() -> None:
    # Boxing Day (UK, Mon Dec 28 2026 as the substitute day) and Jan 1.
    assert cadence.is_business_day(date(2026, 12, 28), "US")
    assert not cadence.is_business_day(date(2026, 12, 28), "GB")
    assert not cadence.is_business_day(date(2026, 7, 4), "US")  # a Saturday anyway
    assert not cadence.is_business_day(date(2027, 7, 5), "US")  # Independence Day observed
    assert cadence.is_business_day(date(2027, 7, 5), "GB")
    assert cadence.is_business_day(date(2027, 3, 3), "ZZ")  # unknown country: weekends only


def test_call_windows() -> None:
    def at(h: int, m: int = 0, day: int = 15) -> datetime:  # Dec 15 2026 is a Tuesday
        return datetime(2026, 12, day, h, m)
    assert [cadence.window(at(h, m)) for h, m in [(7, 59), (8, 0), (9, 59), (10, 0), (15, 59),
                                                  (16, 0), (17, 29), (17, 30), (18, 0)]] == \
        ["closed", "best", "best", "business", "business", "best", "best", "business", "closed"]
    assert cadence.window(at(9, day=19)) == "closed"  # Saturday
    assert cadence.window(None) == "unknown"


def test_time_zones() -> None:
    def zone(person: str | None, hq: str, state: str | None = None) -> str | None:
        c = Company(name="A", domain="a.example", website="https://a.example", hq_country=hq,
                    hq_state=state)
        p = Contact(company_id=c.id, full_name="Dana Example", title="VP People",
                    persona="CHRO/VP People", seniority="VP", location_country=person)
        z = cadence.contact_zone(p, c)
        return z.key if z else None
    assert zone("US", "US", "CA") == "America/Los_Angeles"
    assert zone(None, "US", "TX") == "America/Chicago"
    assert zone("US", "US") is None  # a US state is needed to know the zone
    assert zone("US", "GB") is None
    assert zone("DE", "US", "NY") == "Europe/Berlin"
    assert zone("BR", "US") == "America/Sao_Paulo"
    assert zone("PL", "US") == "Europe/Warsaw"
    assert set(cadence.US_STATE_TZ) >= {"AL", "WY", "DC", "HI", "AK"}
    assert all(ZoneInfo(tz) for tz in cadence.US_STATE_TZ.values())


def test_logging_touches_runs_the_cadence(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    person = db.list_contacts(c.id)[0]
    start = datetime(2027, 3, 1, 15, tzinfo=UTC)  # a Monday
    workflow.log_touch(c.domain, person.id, "call", "no_answer", at=start)
    steps = [t for t in db.list_tasks(c.domain) if t.kind == "cadence_step"]
    assert [(t.step, t.channel, t.due) for t in steps] == [
        (2, "email", date(2027, 3, 3)), (3, "call", date(2027, 3, 5)),
        (4, "linkedin", date(2027, 3, 8)), (5, "email", date(2027, 3, 12))]
    assert steps[0].title == f"Step 2: email {person.full_name}"
    assert db.get_state(c.domain).status == "Contacted"
    workflow.log_touch(c.domain, person.id, "email", "sent", at=start.replace(day=3))
    assert [t.step for t in db.list_tasks(c.domain) if t.kind == "cadence_step"] == [3, 4, 5]
    t = workflow.log_touch(c.domain, person.id, "call", "meeting_booked", "Demo Tuesday",
                           at=start.replace(day=5))
    assert t.step == 3 and t.note == "Demo Tuesday"
    assert [x for x in db.list_tasks(c.domain) if x.kind == "cadence_step"] == []
    assert db.get_state(c.domain).status == "Contacted"  # the handoff gate decides the rest
    assert [x.outcome for x in db.list_touches(c.domain)] == ["no_answer", "sent",
                                                              "meeting_booked"]


def test_meeting_booked_needs_a_complete_handoff(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    with pytest.raises(ValueError, match="Missing: pain, impact, current vendor or process"):
        workflow.set_status(c.domain, "Meeting booked")
    partial = Handoff(pain="Waiting months for entities", impact="Two hires slipped a quarter")
    workflow.save_handoff(c.domain, partial)
    assert db.get_state(c.domain).handoff.completeness() == pytest.approx(2 / 6)
    with pytest.raises(ValueError, match="Missing: current vendor or process, timeline"):
        workflow.set_status(c.domain, "Meeting booked")
    workflow.save_handoff(c.domain, partial.model_copy(update={
        "current_process": "Oyster in Germany, nothing in Brazil", "timeline": "Q2 hires",
        "decision_process": "VP People decides, CFO signs", "next_step": date(2027, 3, 9)}))
    workflow.set_status(c.domain, "Meeting booked")
    assert db.get_state(c.domain).status == "Meeting booked"
    audit = [e.detail for e in db.list_audit() if e.action == "account_update"]
    assert not any("Waiting months" in d for d in audit)  # the audit never holds the text


def test_erasing_a_person_keeps_counts_but_not_the_person(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    person = db.list_contacts(c.id)[0]
    workflow.log_touch(c.domain, person.id, "call", "conversation", "Said Ana handles payroll")
    compliance.erase_contact(person.id)
    [t] = db.list_touches(c.domain)
    assert (t.contact_id, t.note, t.outcome) == (None, "", "conversation")
    assert [x for x in db.list_tasks(c.domain) if x.kind == "cadence_step"] == []
