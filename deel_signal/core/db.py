"""SQLite engine plus the few repository functions the app needs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, event
from sqlmodel import Session, SQLModel, col, create_engine, delete, func, or_, select

from deel_signal.core.config import get_settings
from deel_signal.core.models import (
    AccountRow,
    AccountState,
    AiOutputRow,
    AuditLog,
    Company,
    CompanyRow,
    Contact,
    ContactRow,
    EnrichmentJob,
    HttpCacheRow,
    JobRow,
    JobSnapshot,
    Sequence,
    SequenceRow,
    StatusChangeRow,
    SuppressionEntry,
    Task,
    TaskRow,
    Touch,
    TouchRow,
    utcnow,
)


@lru_cache
def _engine_for(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Streamlit serves each session on its own thread, so one connection pool spans threads.
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _pragmas(conn: Any, _record: Any) -> None:
        # WAL: readers never block the writer, and a commit doesn't wait on a disk sync. A
        # crash can lose the last commit but never corrupts the file. Copy the database with
        # `sqlite3 var/deel_signal.db ".backup copy.db"`, not by copying the file.
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")

    SQLModel.metadata.create_all(engine)
    return engine


def get_engine() -> Engine:
    return _engine_for(get_settings().db_path)


@contextmanager
def session() -> Iterator[Session]:
    # expire_on_commit=False: returned rows (e.g. AuditLog) stay readable after the session closes.
    with Session(get_engine(), expire_on_commit=False) as s:
        yield s
        s.commit()


def reset_db() -> None:
    """Drop and recreate every table. Used by the demo seed only."""
    engine = get_engine()
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)


def save_company(c: Company) -> None:
    with session() as s:
        s.merge(CompanyRow(id=str(c.id), domain=c.domain, total_score=c.total_score,
                           data=c.model_dump(mode="json")))


def list_companies(market_only: bool = False) -> list[Company]:
    """market_only: just the companies the rep prospects (ONLY_HQ_COUNTRY). Compliance work
    (retention, data subject requests) always sees every company."""
    with session() as s:
        rows = s.exec(select(CompanyRow).order_by(CompanyRow.total_score.desc()))  # type: ignore[attr-defined]
        companies = [Company.model_validate(r.data) for r in rows]
    if market_only:
        settings = get_settings()
        companies = [c for c in companies if settings.in_market(c.hq_country)]
    return companies


def get_company(company_id: UUID) -> Company | None:
    with session() as s:
        row = s.get(CompanyRow, str(company_id))
        return Company.model_validate(row.data) if row else None


def get_company_by_domain(domain: str) -> Company | None:
    with session() as s:
        row = s.exec(select(CompanyRow).where(CompanyRow.domain == domain)).first()
        return Company.model_validate(row.data) if row else None


def save_snapshot(domain: str, by_country: dict[str, int]) -> None:
    with session() as s:
        s.add(JobSnapshot(domain=domain, total_roles=sum(by_country.values()),
                          by_country=by_country))


def list_snapshots(domain: str) -> list[JobSnapshot]:
    with session() as s:
        q = select(JobSnapshot).where(JobSnapshot.domain == domain).order_by(JobSnapshot.taken_at)  # type: ignore[arg-type]
        return list(s.exec(q))


def save_contact(c: Contact) -> None:
    with session() as s:
        s.merge(ContactRow(id=str(c.id), company_id=str(c.company_id),
                           email=c.work_email.value.lower() if c.work_email else None,
                           country=c.location_country, data=c.model_dump(mode="json")))


def get_contact(contact_id: UUID) -> Contact | None:
    with session() as s:
        row = s.get(ContactRow, str(contact_id))
        return Contact.model_validate(row.data) if row else None


def list_contacts(company_id: UUID | None = None) -> list[Contact]:
    with session() as s:
        q = select(ContactRow)
        if company_id is not None:
            q = q.where(ContactRow.company_id == str(company_id))
        return [Contact.model_validate(r.data) for r in s.exec(q)]


def save_job(j: EnrichmentJob) -> None:
    with session() as s:
        s.merge(JobRow(id=str(j.id), company_id=str(j.company_id) if j.company_id else None,
                       data=j.model_dump(mode="json")))


def list_jobs() -> list[EnrichmentJob]:
    with session() as s:
        return [EnrichmentJob.model_validate(r.data) for r in s.exec(select(JobRow))]


def audit(action: str, source: str, detail: str = "", request_id: str | None = None) -> None:
    with session() as s:
        s.add(AuditLog(action=action, source=source, detail=detail, request_id=request_id))


def list_audit(limit: int = 500) -> list[AuditLog]:
    with session() as s:
        q = select(AuditLog).order_by(AuditLog.at.desc()).limit(limit)  # type: ignore[attr-defined]
        return list(s.exec(q))


def get_ai_output(key: str) -> dict[str, Any] | None:
    with session() as s:
        row = s.get(AiOutputRow, key)
        return row.data if row else None


def save_ai_output(key: str, kind: str, subject: str, data: dict[str, Any]) -> None:
    with session() as s:
        s.merge(AiOutputRow(key=key, kind=kind, subject=subject, data=data))


def get_sequence(contact_id: UUID) -> Sequence | None:
    with session() as s:
        row = s.get(SequenceRow, str(contact_id))
        return Sequence.model_validate(row.data) if row else None


def save_sequence(seq: Sequence) -> None:
    with session() as s:
        s.merge(SequenceRow(contact_id=str(seq.contact_id), data=seq.model_dump(mode="json")))


def delete_sequence(contact_id: UUID) -> None:
    with session() as s:
        if row := s.get(SequenceRow, str(contact_id)):
            s.delete(row)


def list_ai_outputs(subject: str) -> list[dict[str, Any]]:
    with session() as s:
        return [r.data for r in s.exec(select(AiOutputRow).where(AiOutputRow.subject == subject))]


def delete_ai_outputs(subject: str) -> int:
    with session() as s:
        rows = list(s.exec(select(AiOutputRow).where(AiOutputRow.subject == subject)))
        for r in rows:
            s.delete(r)
        return len(rows)


def delete_contact(contact_id: UUID) -> None:
    with session() as s:
        if row := s.get(ContactRow, str(contact_id)):
            s.delete(row)


def _mentions(texts: list[str]) -> Any:
    return or_(*(col(HttpCacheRow.body).contains(t, autoescape=True) for t in texts))


def count_cache_containing(texts: list[str]) -> int:
    if not texts:
        return 0
    with session() as s:
        return s.exec(select(func.count()).select_from(HttpCacheRow).where(_mentions(texts))).one()


def delete_domains(domains: set[str]) -> int:
    """Every row about these accounts, in every table: the account, its people, jobs, status,
    history, touches, tasks, snapshots, saved sequences and AI output. Returns accounts removed."""
    if not domains:
        return 0
    with session() as s:
        ids = list(s.exec(select(CompanyRow.id).where(col(CompanyRow.domain).in_(domains))))
        people = list(s.exec(select(ContactRow.id).where(col(ContactRow.company_id).in_(ids))))
        tables: list[tuple[type[SQLModel], Any, Any]] = [
            (ContactRow, ContactRow.company_id, ids), (JobRow, JobRow.company_id, ids),
            (AccountRow, AccountRow.domain, domains),
            (StatusChangeRow, StatusChangeRow.domain, domains),
            (TouchRow, TouchRow.domain, domains), (TaskRow, TaskRow.domain, domains),
            (JobSnapshot, JobSnapshot.domain, domains),
            (SequenceRow, SequenceRow.contact_id, people),
            (AiOutputRow, AiOutputRow.subject, [*domains, *people]),
            (CompanyRow, CompanyRow.domain, domains),
        ]
        for table, column, values in tables:
            s.exec(delete(table).where(col(column).in_(values)))
        return len(ids)


def delete_cache_containing(texts: list[str]) -> int:
    """Drop cached web pages that mention any of texts (a DSR erasure reaches the cache too)."""
    if not texts:
        return 0
    with session() as s:
        n = s.exec(select(func.count()).select_from(HttpCacheRow).where(_mentions(texts))).one()
        s.exec(delete(HttpCacheRow).where(_mentions(texts)))
        return n


def list_suppression() -> list[SuppressionEntry]:
    with session() as s:
        q = select(SuppressionEntry).order_by(col(SuppressionEntry.created_at).desc())
        return list(s.exec(q))


def add_suppression(kind: str, value: str, reason: str = "") -> bool:
    """Value must already be normalized (see compliance.normalize). False if already listed."""
    with session() as s:
        exists = s.exec(select(SuppressionEntry).where(SuppressionEntry.kind == kind,
                                                       SuppressionEntry.value == value)).first()
        if exists:
            return False
        s.add(SuppressionEntry(kind=kind, value=value, reason=reason))
        return True


def delete_suppression(ids: list[int]) -> None:
    with session() as s:
        s.exec(delete(SuppressionEntry).where(col(SuppressionEntry.id).in_(ids)))


# --- The rep's side: account state, status history, tasks ---------------------------------------


def get_state(domain: str) -> AccountState:
    """The saved state, or a fresh "New" one for an account the rep hasn't touched."""
    with session() as s:
        row = s.get(AccountRow, domain)
        return AccountState.model_validate(row.data) if row else AccountState(domain=domain)


def list_states() -> dict[str, AccountState]:
    with session() as s:
        return {r.domain: AccountState.model_validate(r.data) for r in s.exec(select(AccountRow))}


def save_state(state: AccountState, at: datetime | None = None) -> None:
    """Save, and record a status change in the history when the status moved. at backdates
    the change (the demo seed uses it)."""
    at = at or utcnow()
    state = state.model_copy(update={"updated_at": at})
    with session() as s:
        row = s.get(AccountRow, state.domain)
        before = row.data["status"] if row else "New"
        if before != state.status:
            s.add(StatusChangeRow(domain=state.domain, from_status=before,
                                  to_status=state.status, at=at))
        s.merge(AccountRow(domain=state.domain, status=state.status,
                           data=state.model_dump(mode="json")))


def list_status_changes(domain: str | None = None) -> list[StatusChangeRow]:
    with session() as s:
        q = select(StatusChangeRow).order_by(col(StatusChangeRow.at))
        if domain is not None:
            q = q.where(StatusChangeRow.domain == domain)
        return list(s.exec(q))


def save_task(t: Task) -> None:
    with session() as s:
        s.merge(TaskRow(id=str(t.id), domain=t.domain, due=t.due, data=t.model_dump(mode="json")))


def list_tasks(domain: str | None = None, open_only: bool = True) -> list[Task]:
    with session() as s:
        q = select(TaskRow).order_by(col(TaskRow.due))
        if domain is not None:
            q = q.where(TaskRow.domain == domain)
        tasks = [Task.model_validate(r.data) for r in s.exec(q)]
    return [t for t in tasks if not (open_only and t.done_at)]


def save_touch(t: Touch) -> None:
    with session() as s:
        s.merge(TouchRow(id=str(t.id), domain=t.domain,
                         contact_id=str(t.contact_id) if t.contact_id else None, at=t.at,
                         data=t.model_dump(mode="json")))


def list_touches(domain: str | None = None, contact_id: UUID | None = None) -> list[Touch]:
    """Oldest first."""
    with session() as s:
        q = select(TouchRow).order_by(col(TouchRow.at))
        if domain is not None:
            q = q.where(TouchRow.domain == domain)
        if contact_id is not None:
            q = q.where(TouchRow.contact_id == str(contact_id))
        return [Touch.model_validate(r.data) for r in s.exec(q)]


def anonymize_touches(contact_id: UUID) -> int:
    """For an erased person: drop who it was and the free-text note, keep the touch for counts."""
    with session() as s:
        rows = list(s.exec(select(TouchRow).where(TouchRow.contact_id == str(contact_id))))
        for r in rows:
            t = Touch.model_validate(r.data).model_copy(update={"contact_id": None, "note": ""})
            r.contact_id, r.data = None, t.model_dump(mode="json")
            s.add(r)
        return len(rows)


def delete_contact_tasks(contact_id: UUID) -> int:
    with session() as s:
        rows = [r for r in s.exec(select(TaskRow)) if r.data.get("contact_id") == str(contact_id)]
        for r in rows:
            s.delete(r)
        return len(rows)


def delete_tasks(domain: str, kind: str) -> int:
    with session() as s:
        rows = [r for r in s.exec(select(TaskRow).where(TaskRow.domain == domain))
                if r.data["kind"] == kind]
        for r in rows:
            s.delete(r)
        return len(rows)
