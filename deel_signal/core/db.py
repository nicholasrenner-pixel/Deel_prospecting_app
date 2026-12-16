"""SQLite engine plus the few repository functions the app needs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from deel_signal.core.config import get_settings
from deel_signal.core.models import (
    AiOutputRow,
    AuditLog,
    Company,
    CompanyRow,
    Contact,
    ContactRow,
    EnrichmentJob,
    JobRow,
    JobSnapshot,
    Sequence,
    SequenceRow,
)


@lru_cache
def _engine_for(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Streamlit serves each session on its own thread, so one connection pool spans threads.
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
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


def list_companies() -> list[Company]:
    with session() as s:
        rows = s.exec(select(CompanyRow).order_by(CompanyRow.total_score.desc()))  # type: ignore[attr-defined]
        return [Company.model_validate(r.data) for r in rows]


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
