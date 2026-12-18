"""Call mode: the queue order, logging with one key, and the account's handoff and touches."""

from datetime import UTC, date, datetime
from pathlib import Path

from streamlit.testing.v1 import AppTest

from deel_signal.core import cadence, db, workflow
from deel_signal.core.models import AccountState, Company, Contact

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def person(c: Company, name: str, country: str | None = None, score: float = 0) -> Contact:
    return Contact(company_id=c.id, full_name=name, title="VP People", persona="CHRO/VP People",
                   seniority="VP", location_country=country, contact_score=score)


def test_queue_puts_the_best_window_first_and_skips_who_cant_be_worked() -> None:
    def co(name: str, state: str, score: float, temp: str = "WARM") -> Company:
        return Company(name=name, domain=f"{name.lower()}.example",
                       website=f"https://{name.lower()}.example", hq_country="US", hq_state=state,
                       total_score=score, temperature=temp)  # type: ignore[arg-type]
    east, west, cold = co("East", "NY", 60), co("West", "CA", 90), co("Nurt", "TX", 80, "NURTURE")
    booked = co("Booked", "NY", 99)
    people = [person(east, "Ann East"), person(west, "Bo West"), person(cold, "Cy Nurture"),
              person(booked, "Di Booked"),
              person(east, "Ed Blocked").model_copy(update={"do_not_contact": True})]
    states = {booked.domain: AccountState(domain=booked.domain, status="Meeting booked")}
    now = datetime(2026, 12, 15, 14, 30, tzinfo=UTC)  # 9:30 in New York, 6:30 in LA
    q = cadence.call_queue([east, west, cold, booked], people, states, now)
    assert [(i.contact.full_name, i.window) for i in q] == [("Ann East", "best"),
                                                           ("Bo West", "closed")]
    assert f"{q[0].local:%H:%M}" == "09:30"


def test_call_mode_logs_with_one_key_and_moves_on(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/call_mode.py")
    at.run()
    assert not at.exception
    first = at.subheader[0].value
    shortcuts = {b.label: b.proto.shortcut for b in at.button if b.key and
                 b.key.startswith("outcome_")}
    assert shortcuts == {"No answer": "1", "Left voicemail": "2", "Gatekeeper": "3",
                         "Conversation": "4", "Meeting booked": "5", "Not interested": "n"}
    before = len(db.list_touches())
    at.text_input(key="call_note").input("Ask for Priya next time")
    at.button(key="outcome_no_answer").click().run()
    assert not at.exception
    t = max(db.list_touches(), key=lambda x: x.at)
    assert len(db.list_touches()) == before + 1
    assert (t.channel, t.outcome, t.note) == ("call", "no_answer", "Ask for Priya next time")
    who = db.get_contact(t.contact_id) if t.contact_id else None
    assert who and who.full_name == first
    assert at.subheader[0].value != first  # moved to the next person
    at.button(key="outcome_meeting_booked").click().run()
    assert any("Fill in the AE handoff" in s.value for s in at.success)


def test_account_page_gates_meeting_booked_on_the_handoff(new_account: Company) -> None:
    c = new_account
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/account.py")
    at.query_params["account"] = c.domain
    at.run()
    at.selectbox(key=f"status_{c.domain}").set_value("Meeting booked").run()
    assert not at.exception
    assert db.get_state(c.domain).status == "New"
    assert any("Fill in the AE handoff first" in e.value for e in at.error)
    k = f"handoff_{c.domain}_"
    for field, text in [("pain", "Entities take months"), ("impact", "Two hires slipped"),
                        ("current_process", "Oyster"), ("timeline", "Q2"),
                        ("decision_process", "VP People and CFO")]:
        at.text_area(key=k + field).input(text)
    at.date_input(key=k + "next_step").set_value(date(2027, 3, 9))
    at.button(key=f"FormSubmitter:handoff_form_{c.domain}-Save handoff").click().run()
    assert not db.get_state(c.domain).handoff.missing()
    at.selectbox(key=f"status_{c.domain}").set_value("Meeting booked").run()
    assert db.get_state(c.domain).status == "Meeting booked"


def test_follow_ups_due_show_on_the_pipeline(new_account: Company) -> None:
    c = new_account
    p = db.list_contacts(c.id)[0]
    workflow.log_touch(c.domain, p.id, "call", "no_answer",
                       at=datetime(2026, 1, 5, 15, tzinfo=UTC))  # long ago: all overdue
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    text = " ".join(m.value for m in at.markdown)
    assert ":red-badge[Overdue" in text and f"Step 2: email {p.full_name}" in text
