"""The rep's actions on an account. Each one saves the state, keeps the account's tasks in step
and re-scores it, so its temperature everywhere matches what the rep just decided."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from deel_signal.core import cadence, db
from deel_signal.core.models import (
    HANDOFF_REQUIRED,
    AccountState,
    AccountStatus,
    Company,
    DqReason,
    Handoff,
    Outcome,
    RedFlag,
    Task,
    Touch,
    TouchChannel,
    utcnow,
)
from deel_signal.core.scoring import DQ_REASON_LABELS, active_config, apply_score

RENEWAL_LEAD_DAYS = 120  # reach out this long before a locked-in contract renews


def _update(state: AccountState, **changes: Any) -> AccountState:
    """A copy with the changes, validated (model_copy alone would skip the validators)."""
    return AccountState.model_validate({**state.model_dump(), **changes})


def _commit(state: AccountState, detail: str) -> Company | None:
    db.save_state(state)
    sync_renewal_task(state)
    if state.status not in cadence.WORKABLE:
        close_cadence(state.domain)
    db.audit("account_update", "rep", f"{state.domain}: {detail}")
    company = db.get_company_by_domain(state.domain)
    if company is None:
        return None
    company = apply_score(company, active_config(), utcnow(), state)
    db.save_company(company)
    return company


def close_cadence(domain: str, at: datetime | None = None) -> int:
    """Booked, nurture or disqualified: nobody at the account has a next step any more."""
    steps = [t for t in db.list_tasks(domain) if t.kind == "cadence_step"]
    for t in steps:
        db.save_task(t.model_copy(update={"done_at": at or utcnow()}))
    return len(steps)


def renewal_due(renewal: date, today: date) -> date:
    """120 days before renewal, or today if that's already past."""
    return max(today, renewal - timedelta(days=RENEWAL_LEAD_DAYS))


def sync_renewal_task(state: AccountState) -> None:
    """One open renewal follow-up per locked-in account, due 120 days before renewal."""
    open_tasks = [t for t in db.list_tasks(state.domain) if t.kind == "renewal_follow_up"]
    renewal = state.contract_renewal_date
    wanted = "legacy_lock_in" in state.red_flags and renewal is not None
    if wanted and renewal is not None:
        vendor = state.locked_vendor or "current HR or payroll"
        title = f"Reach out before the {vendor} contract renews on {renewal:%b %d, %Y}"
        due = renewal_due(renewal, utcnow().date())
        if open_tasks and (open_tasks[0].title, open_tasks[0].due) == (title, due):
            return
        db.delete_tasks(state.domain, "renewal_follow_up")
        db.save_task(Task(domain=state.domain, kind="renewal_follow_up", title=title, due=due))
    elif open_tasks:
        db.delete_tasks(state.domain, "renewal_follow_up")


def set_red_flags(domain: str, flags: Iterable[RedFlag], renewal: date | None = None,
                  vendor: str = "") -> Company | None:
    """Raises ValueError for a lock-in without a renewal date. A new lock-in moves the account
    to Nurture unless it is disqualified or has a meeting booked."""
    state = db.get_state(domain)
    flags = sorted(set(flags))
    lock_in = "legacy_lock_in" in flags
    status: AccountStatus = state.status
    if lock_in and "legacy_lock_in" not in state.red_flags and status not in (
            "Disqualified", "Meeting booked"):
        status = "Nurture"
    new = _update(state, red_flags=flags, status=status,
                  contract_renewal_date=renewal if lock_in else None,
                  locked_vendor=vendor.strip() if lock_in else "")
    return _commit(new, f"red flags set to {', '.join(flags) or 'none'}")


HANDOFF_LABEL = {"pain": "pain", "impact": "impact",
                 "current_process": "current vendor or process", "timeline": "timeline",
                 "decision_process": "decision process", "next_step": "next-step date"}


def set_status(domain: str, status: AccountStatus) -> Company | None:
    """Any status but Disqualified, which needs disqualify() and a reason code. Moving off
    Disqualified clears the reason. "Meeting booked" needs a complete AE handoff."""
    if status == "Disqualified":
        raise ValueError("Disqualify an account with a reason code.")
    state = db.get_state(domain)
    if status == "Meeting booked" and (missing := state.handoff.missing()):
        raise ValueError("Fill in the AE handoff first. Missing: "
                         + ", ".join(HANDOFF_LABEL[k] for k in missing) + ".")
    return _commit(_update(state, status=status, dq_reason=None, dq_note=""),
                   f"status {state.status} -> {status}")


def save_handoff(domain: str, handoff: Handoff) -> Company | None:
    """Save what the AE needs. The audit records which fields are filled, never their text."""
    state = db.get_state(domain)
    filled = len(HANDOFF_REQUIRED) - len(handoff.missing())
    return _commit(_update(state, handoff=handoff.model_dump()),
                   f"AE handoff saved, {filled} of {len(HANDOFF_REQUIRED)} required fields")


def save_notes(domain: str, notes: str) -> Company | None:
    return _commit(_update(db.get_state(domain), notes=notes.strip()), "research notes saved")


def log_touch(domain: str, contact_id: UUID | None, channel: TouchChannel, outcome: Outcome,
              note: str = "", at: datetime | None = None) -> Touch:
    """Record a touch the rep made. The first touch on a person schedules the rest of the
    cadence; each later one ticks off the next step; a meeting, a reply or a no ends it.
    The first touch moves a New account to Contacted, a conversation or reply to Working.
    A booked meeting doesn't change the status: that needs the AE handoff (set_status)."""
    at = at or utcnow()
    previous = db.list_touches(contact_id=contact_id) if contact_id else []
    touch = Touch(domain=domain, contact_id=contact_id, channel=channel, step=len(previous) + 1,
                  outcome=outcome, note=note.strip(), at=at)
    db.save_touch(touch)
    if contact_id:
        advance_cadence(domain, contact_id, touch, first=not previous)
    state = db.get_state(domain)
    status: AccountStatus = state.status
    if status == "New":
        status = "Contacted"
    if outcome in ("conversation", "replied") and status in ("New", "Contacted"):
        status = "Working"
    _commit(_update(state, status=status),
            f"logged {channel}: {cadence.OUTCOME_LABEL[outcome]}")
    return touch


def advance_cadence(domain: str, contact_id: UUID, touch: Touch, first: bool) -> None:
    open_steps = [t for t in db.list_tasks(domain) if t.kind == "cadence_step"
                  and t.contact_id == contact_id]
    if first:
        person = db.get_contact(contact_id)
        company = db.get_company_by_domain(domain)
        country = (person.location_country if person else None) or (
            company.hq_country if company else None)
        name = person.full_name if person else "the contact"
        for i, (step, due) in enumerate(cadence.schedule(touch.at.date(), country), start=2):
            db.save_task(Task(domain=domain, kind="cadence_step", contact_id=contact_id, step=i,
                              channel=step.channel, due=due,
                              title=f"Step {i}: {step.channel} {name}"))
        open_steps = [] if touch.outcome not in cadence.ENDS_CADENCE else [
            t for t in db.list_tasks(domain) if t.kind == "cadence_step"
            and t.contact_id == contact_id]
    elif open_steps and touch.outcome not in cadence.ENDS_CADENCE:
        open_steps = open_steps[:1]  # this touch is the next step
    for t in open_steps:
        db.save_task(t.model_copy(update={"done_at": touch.at}))


def disqualify(domain: str, reason: DqReason, note: str = "") -> Company | None:
    state = db.get_state(domain)
    new = _update(state, status="Disqualified", dq_reason=reason, dq_note=note.strip())
    return _commit(new, f"disqualified: {DQ_REASON_LABELS[reason]}")
