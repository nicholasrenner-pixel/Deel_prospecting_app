"""`python -m deel_signal.seed`: reset the DB and load the fictional demo dataset.

Seed dates are relative to an anchor; every date is shifted by (now - anchor) on load, so the
demo always reads "raised 47 days ago" no matter when you run it.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import structlog
from pydantic import BaseModel

from deel_signal.core import db
from deel_signal.core.config import configure_logging, get_settings
from deel_signal.core.models import Company, Contact, EnrichmentJob, FieldValue, utcnow
from deel_signal.core.scoring import apply_score, contact_score, load_config


class SeedFile(BaseModel):
    anchor: datetime
    companies: list[Company]
    contacts: list[Contact]
    jobs: list[EnrichmentJob]


def _shift_field(f: FieldValue | None, delta: timedelta) -> None:
    if f is not None:
        f.retrieved_at += delta


def load_seed(path: Path, now: datetime) -> SeedFile:
    seed = SeedFile.model_validate(json.loads(path.read_text(encoding="utf-8")))
    delta = now - seed.anchor
    for c in seed.companies:
        for s in c.signals:
            s.detected_at += delta
        if c.last_funding_date:
            c.last_funding_date += timedelta(days=delta.days)
        _shift_field(c.linkedin_company_url, delta)
    for p in seed.contacts:
        for f in (p.work_email, p.business_phone, p.linkedin_url):
            _shift_field(f, delta)
    for j in seed.jobs:
        j.started_at += delta
        if j.finished_at:
            j.finished_at += delta
    return seed


def main() -> None:
    configure_logging()
    log = structlog.get_logger()
    settings = get_settings()
    now = utcnow()
    seed = load_seed(settings.seed_path, now)
    cfg = load_config(settings.scoring_config)

    db.reset_db()
    employees = {}
    for c in seed.companies:
        db.save_company(apply_score(c, cfg, now))
        employees[c.id] = c.employee_count
    for p in seed.contacts:
        p.contact_score = contact_score(p, cfg, employees.get(p.company_id))
        db.save_contact(p)
    for j in seed.jobs:
        db.save_job(j)
    detail = (f"Loaded {len(seed.companies)} fictional companies, {len(seed.contacts)} contacts, "
              f"{len(seed.jobs)} jobs")
    db.audit("seed", "demo_seed", detail)
    log.info("demo_seed_loaded", db=str(settings.db_path), detail=detail)


if __name__ == "__main__":
    main()
