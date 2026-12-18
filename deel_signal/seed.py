"""`python -m deel_signal.seed`: reset the DB and load the fictional demo dataset.

Seed dates are relative to an anchor; every date is shifted by (now - anchor) on load, so the
demo always reads "raised 47 days ago" no matter when you run it.

restore_samples() and delete_samples() add or remove only fictional accounts (the reserved
.example and .test domains), for the Data providers page: real accounts are never touched.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import structlog
from pydantic import BaseModel

from deel_signal.core import db, migrate, workflow
from deel_signal.core.cadence import WORKABLE
from deel_signal.core.config import configure_logging, get_settings
from deel_signal.core.dedupe import is_demo_domain
from deel_signal.core.models import (
    AccountState,
    AccountStatus,
    Company,
    Contact,
    EnrichmentJob,
    FieldValue,
    Touch,
    utcnow,
)
from deel_signal.core.scoring import active_config, rescore_all


class StatusEvent(BaseModel):
    domain: str
    status: AccountStatus
    at: datetime


class SeedFile(BaseModel):
    anchor: datetime
    companies: list[Company]
    contacts: list[Contact]
    jobs: list[EnrichmentJob]
    states: list[AccountState] = []  # final state of each worked account
    history: list[StatusEvent] = []  # the status changes that led there, oldest first
    touches: list[Touch] = []


def _shift_field(f: FieldValue | None, delta: timedelta) -> None:
    if f is not None:
        f.retrieved_at += delta


def load_seed(path: Path, now: datetime) -> SeedFile:
    seed = SeedFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    delta = now - seed.anchor
    days = timedelta(days=delta.days)
    for c in seed.companies:
        for s in c.signals:
            s.detected_at += delta
        if c.last_funding_date:
            c.last_funding_date += days
        _shift_field(c.linkedin_company_url, delta)
    for p in seed.contacts:
        p.collected_at += delta
        for f in (p.work_email, p.business_phone, p.linkedin_url):
            _shift_field(f, delta)
    for j in seed.jobs:
        j.started_at += delta
        if j.finished_at:
            j.finished_at += delta
    for st in seed.states:
        st.updated_at += delta
        if st.handoff.next_step:
            st.handoff.next_step += days
        if st.contract_renewal_date:
            st.contract_renewal_date += days
    for e in seed.history:
        e.at += delta
    for t in seed.touches:
        t.at += delta
    return seed


def _write(seed: SeedFile, now: datetime) -> list[Company]:
    """Store the seed's accounts that aren't stored yet, with their people, jobs, status
    history and touches; the cadence tasks come from replaying the touches. Rows already there
    are never changed: an id that is taken (by an older copy of the seed) gets a fresh one."""
    have = {c.domain for c in db.list_companies()}
    taken = ({c.id for c in db.list_companies()} | {p.id for p in db.list_contacts()}
             | {j.id for j in db.list_jobs()} | {t.id for t in db.list_touches()})
    ids: dict[UUID, UUID] = {}

    def fresh(old: UUID) -> UUID:
        return ids.setdefault(old, uuid4() if old in taken else old)

    added = [c for c in seed.companies if c.domain not in have]
    domains = {c.domain for c in added}
    company_ids = {c.id for c in added}
    for c in added:
        db.save_company(c.model_copy(update={"id": fresh(c.id)}))
    for p in seed.contacts:
        if p.company_id in company_ids:
            db.save_contact(p.model_copy(update={"id": fresh(p.id),
                                                 "company_id": fresh(p.company_id)}))
    for j in seed.jobs:
        if j.domain in domains:
            db.save_job(j.model_copy(update={
                "id": fresh(j.id), "company_id": j.company_id and fresh(j.company_id)}))
    final = {s.domain: s for s in seed.states if s.domain in domains}
    events = [e for e in seed.history if e.domain in final]
    for i, e in enumerate(events):
        last = all(later.domain != e.domain for later in events[i + 1:])
        db.save_state(final[e.domain] if last else AccountState(domain=e.domain, status=e.status),
                      at=e.at)
    started: set[UUID] = set()
    for t in sorted(seed.touches, key=lambda t: t.at):
        if t.domain not in domains or t.contact_id is None:
            continue
        touch = t.model_copy(update={"id": fresh(t.id), "contact_id": fresh(t.contact_id)})
        db.save_touch(touch)
        workflow.advance_cadence(t.domain, fresh(t.contact_id), touch,
                                 first=t.contact_id not in started)
        started.add(t.contact_id)
    for s in final.values():
        workflow.sync_renewal_task(s)
        if s.status not in WORKABLE:
            workflow.close_cadence(s.domain, at=max(e.at for e in events if e.domain == s.domain))
    rescore_all(active_config(), now)
    return added


def restore_samples(now: datetime | None = None) -> int:
    """Add back the fictional accounts that are missing. Real accounts are left alone."""
    seed = load_seed(get_settings().seed_path, now or utcnow())
    n = len(_write(seed, now or utcnow()))
    db.audit("seed", "demo_seed", f"Restored {n} fictional sample accounts")
    return n


def delete_samples() -> int:
    """Remove every fictional account (.example, .test) and everything about it. Nothing else."""
    n = db.delete_domains({c.domain for c in db.list_companies() if is_demo_domain(c.domain)})
    db.audit("seed", "demo_seed", f"Deleted {n} fictional sample accounts")
    return n


def main() -> None:
    configure_logging()
    log = structlog.get_logger()
    settings = get_settings()
    now = utcnow()
    seed = load_seed(settings.seed_path, now)

    db.reset_db()
    _write(seed, now)
    migrate.mark_all_applied()
    detail = (f"Loaded {len(seed.companies)} fictional companies, {len(seed.contacts)} contacts, "
              f"{len(seed.jobs)} jobs, {len(seed.touches)} touches")
    db.audit("seed", "demo_seed", detail)
    log.info("demo_seed_loaded", db=str(settings.db_path), detail=detail)


if __name__ == "__main__":
    main()
