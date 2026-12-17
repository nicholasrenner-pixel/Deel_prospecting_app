"""The rep's actions on an account. Each one saves the state, keeps the account's tasks in step
and re-scores it, so its temperature everywhere matches what the rep just decided."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from deel_signal.core import db
from deel_signal.core.models import (
    AccountState,
    AccountStatus,
    Company,
    DqReason,
    RedFlag,
    Task,
    utcnow,
)
from deel_signal.core.scoring import DQ_REASON_LABELS, active_config, apply_score

RENEWAL_LEAD_DAYS = 120  # reach out this long before a locked-in contract renews


def _update(state: AccountState, **changes: Any) -> AccountState:
    """A copy with the changes, validated (model_copy alone would skip the validators)."""
    return AccountState.model_validate({**state.model_dump(), **changes})


def _commit(state: AccountState, detail: str) -> Company | None:
    db.save_state(state)
    _sync_renewal_task(state)
    db.audit("account_update", "rep", f"{state.domain}: {detail}")
    company = db.get_company_by_domain(state.domain)
    if company is None:
        return None
    company = apply_score(company, active_config(), utcnow(), state)
    db.save_company(company)
    return company


def renewal_due(renewal: date, today: date) -> date:
    """120 days before renewal, or today if that's already past."""
    return max(today, renewal - timedelta(days=RENEWAL_LEAD_DAYS))


def _sync_renewal_task(state: AccountState) -> None:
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


def set_status(domain: str, status: AccountStatus) -> Company | None:
    """Any status but Disqualified, which needs disqualify() and a reason code. Moving off
    Disqualified clears the reason."""
    if status == "Disqualified":
        raise ValueError("Disqualify an account with a reason code.")
    state = db.get_state(domain)
    return _commit(_update(state, status=status, dq_reason=None, dq_note=""),
                   f"status {state.status} -> {status}")


def disqualify(domain: str, reason: DqReason, note: str = "") -> Company | None:
    state = db.get_state(domain)
    new = _update(state, status="Disqualified", dq_reason=reason, dq_note=note.strip())
    return _commit(new, f"disqualified: {DQ_REASON_LABELS[reason]}")
