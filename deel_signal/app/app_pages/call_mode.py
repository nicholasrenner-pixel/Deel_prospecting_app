"""Call mode: one person at a time, in call-window order, logged with one key per outcome.
The app never dials. Call from your own phone, then log what happened."""

from uuid import UUID

import streamlit as st

from deel_signal.ai import briefs, sequences
from deel_signal.app.ai_view import md
from deel_signal.app.ui import heat_pill, show_battlecard
from deel_signal.core import cadence, db, metrics, workflow
from deel_signal.core.battlecards import card_for
from deel_signal.core.cadence import CALL_OUTCOMES, OUTCOME_LABEL, WINDOW_LABEL, QueueItem
from deel_signal.core.models import Outcome, utcnow
from deel_signal.core.scoring import why_now

KEYS: dict[Outcome, str] = {"no_answer": "1", "voicemail": "2", "gatekeeper": "3",
                            "conversation": "4", "meeting_booked": "5", "not_interested": "N"}
WINDOW_BADGE = {"best": "green", "business": "orange", "closed": "red", "unknown": "gray"}
assert set(KEYS) == set(CALL_OUTCOMES)


def _move(ids: list[UUID], i: int, step: int) -> None:
    """Remember the person, not the position: the queue re-sorts as call windows open."""
    st.session_state["call_id"] = ids[(i + step) % len(ids)]


def _log(item: QueueItem, outcome: Outcome, ids: list[UUID], i: int) -> None:
    p, c = item.contact, item.company
    workflow.log_touch(c.domain, p.id, "call", outcome, st.session_state.get("call_note", ""))
    st.session_state["call_note"] = ""
    nxt = next((t for t in db.list_tasks(c.domain) if t.contact_id == p.id), None)
    st.toast(f"Logged {OUTCOME_LABEL[outcome].lower()} for {p.full_name}."
             + (f" Next: {nxt.channel} on {nxt.due:%b %d}." if nxt else ""),
             icon=":material/check:")
    if outcome == "meeting_booked":
        st.session_state["booked"] = (p.full_name, c.name, c.domain)
    _move(ids, i, 1)


@st.dialog("Call mode keys")
def cheatsheet() -> None:
    st.markdown("\n".join(f"- **{k}**: {OUTCOME_LABEL[o]}" for o, k in KEYS.items())
                + "\n- **J** / **K**: next / previous person\n- **H**: this list\n"
                "- **Ctrl+K**: search anything\n\nKeys work when no text box has focus. "
                "Press Esc or click outside a text box first.")


st.title("Call mode")
st.caption("One person at a time, best call window first, then score. The app never dials: "
           "call from your phone, then log what happened with one key.")

companies = db.list_companies(market_only=True)
states = db.list_states()
items = cadence.call_queue(companies, db.list_contacts(), states, utcnow())
due_today = [t for t in db.list_tasks() if t.kind == "cadence_step" and t.channel == "call"
             and t.due <= utcnow().date()]
a, goals = metrics.activity(db.list_touches(), utcnow().date()), cadence.sdr_config().goals
st.caption(f":material/flag: Today: {a.dials_today} of {goals.daily_dials} dials, "
           f"{a.conversations_today} of {goals.daily_conversations} conversations. "
           f"This week: {a.meetings_week} of {goals.weekly_meetings} meetings.")
if due_today:
    st.caption(f":material/event: {len(due_today)} cadence call(s) due today or overdue. "
               "They're in the queue below.")

if booked := st.session_state.get("booked"):
    who, company, domain = booked
    with st.container(border=True):
        st.success(f"Meeting booked with {who} at {company}. Fill in the AE handoff to mark the "
                   "account Meeting booked.", icon=":material/celebration:")
        st.page_link("app_pages/account.py", label="Open the AE handoff",
                     icon=":material/assignment:", query_params={"account": domain})
        if st.button("Dismiss", key="dismiss_booked"):
            del st.session_state["booked"]
            st.rerun()

if not items:
    st.info("Nobody to call right now. Accounts in nurture, disqualified or with a meeting "
            "booked are left out, and so are people on the suppression list.",
            title="The queue is empty", icon=":material/phone_disabled:")
    st.stop()

ids = [x.contact.id for x in items]
current = st.session_state.get("call_id")
i = ids.index(current) if current in ids else 0
item = items[i]
p, c = item.contact, item.company

with st.container(horizontal=True, vertical_alignment="center"):
    st.button("Previous", icon=":material/arrow_back:", shortcut="K", on_click=_move,
              args=(ids, i, -1))
    st.button("Next", icon=":material/arrow_forward:", shortcut="J", on_click=_move,
              args=(ids, i, 1))
    st.caption(f"{i + 1} of {len(items)} in the queue")
    if st.button("Keys", icon=":material/keyboard:", shortcut="H"):
        cheatsheet()

left, right = st.columns([1, 1.4])
with left, st.container(border=True):
    st.subheader(p.full_name, anchor=False)
    st.markdown(f"{md(p.title)} at **{md(c.name)}**")
    st.html(heat_pill(c.temperature))
    when = f"{item.local:%a %H:%M}" if item.local else "Local time unknown"
    st.markdown(f":{WINDOW_BADGE[item.window]}-badge[{WINDOW_LABEL[item.window]}] {when} "
                "their time")
    if p.business_phone:
        ph = p.business_phone
        st.markdown(f":material/call: [{ph.value}](tel:{ph.value})"
                    + (f" :gray-badge[{ph.label.replace('_', ' ')}]" if ph.label else "")
                    + f" :gray[from {ph.source.replace('_', ' ')}]")
    else:
        st.markdown(":material/call: Not available from licensed sources")
    st.caption(f"Why now: {md(why_now(c, 2))}")
    st.page_link("app_pages/account.py", label="Open the account",
                 icon=":material/open_in_new:", query_params={"account": c.domain})

with right, st.container(border=True):
    st.markdown("**Opener**")
    saved = db.get_sequence(p.id)
    if saved:
        st.markdown(md(saved.call_opener))
    elif briefs.grounds(c):
        st.markdown(md(sequences.template_sequence(c, p).call_opener))
    else:
        st.caption("No positive signal to open with yet. Ask about their hiring plans abroad.")
    if card := card_for(c.competitor_in_use):
        with st.expander(f":material/swords: Battlecard: {card.name}"):
            show_battlecard(card)
    past = db.list_touches(contact_id=p.id)
    if past:
        st.markdown("**Before**\n" + "\n".join(
            f"- {t.at:%b %d}: {t.channel} {OUTCOME_LABEL[t.outcome].lower()}"
            + (f". {md(t.note)}" if t.note else "") for t in reversed(past[-4:])))

with st.container(border=True):
    st.text_input("Note", key="call_note", max_chars=500,
                  placeholder="Optional: who to ask for, when to call back")
    with st.container(horizontal=True):
        for outcome, key in KEYS.items():
            st.button(OUTCOME_LABEL[outcome], shortcut=key, key=f"outcome_{outcome}",
                      type="primary" if outcome == "meeting_booked" else "secondary",
                      on_click=_log, args=(item, outcome, ids, i))
