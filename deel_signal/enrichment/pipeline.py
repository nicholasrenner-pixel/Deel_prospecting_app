"""Runs each domain through the collectors, then scores it. Providers and verification join in
Phase 4.

Each stage's status is saved as it finishes, so a crashed or interrupted run leaves a readable job
record. Re-running a domain is idempotent: it updates the same Company and merges signals.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import structlog
from pydantic import BaseModel

from deel_signal.collectors.ats_jobs import AtsJobsCollector
from deel_signal.collectors.base import Collector, CollectorError, Findings
from deel_signal.collectors.news import NewsCollector
from deel_signal.collectors.techstack import TechStackCollector
from deel_signal.collectors.website import WebsiteCollector
from deel_signal.core import db
from deel_signal.core.config import Settings, get_settings
from deel_signal.core.http import Http
from deel_signal.core.models import Company, EnrichmentJob, Signal, utcnow
from deel_signal.core.scoring import apply_score, load_config
from deel_signal.seed import load_seed

log = structlog.get_logger()
UpdateFn = Callable[[str, str, str], None]  # (domain, stage, status)
SCORE = "score"
DEMO_TLDS = (".example", ".test")
# Events stay true once they happened; state signals (hiring footprint, stack) are replaced.
EVENT_SIGNALS = {"funding", "hr_leader_hired", "compliance_event", "headcount_growth"}


def default_collectors(settings: Settings) -> list[Collector]:
    """The collector registry. Order matters: later collectors read earlier findings."""
    return [WebsiteCollector(settings.crawl_max_pages), AtsJobsCollector(), NewsCollector(),
            TechStackCollector()]


def stage_names(collectors: list[Collector]) -> list[str]:
    return [c.name for c in collectors] + [SCORE]


class DiscoveryResult(BaseModel):
    domain: str
    job: EnrichmentJob
    company: Company | None = None
    notes: list[str] = []


def is_demo_domain(domain: str) -> bool:
    return domain.endswith(DEMO_TLDS)


def check_crawler_contact(settings: Settings, domains: list[str]) -> None:
    if not settings.crawler_contact_email.strip() and not all(map(is_demo_domain, domains)):
        raise ValueError("Set CRAWLER_CONTACT_EMAIL in .env first: the crawler tells site owners "
                         "who it is (a User-Agent with a contact address) before fetching.")


async def discover(
    domains: list[str],
    on_update: UpdateFn = lambda *_: None,
    *,
    http: Http | None = None,
    collectors: list[Collector] | None = None,
) -> list[DiscoveryResult]:
    settings = get_settings()
    check_crawler_contact(settings, domains)
    chain = collectors if collectors is not None else default_collectors(settings)
    client = http or Http(settings.user_agent, settings.crawl_seconds_per_request)
    limit = asyncio.Semaphore(settings.max_concurrent_domains)

    async def one(domain: str) -> DiscoveryResult:
        async with limit:
            return await enrich_domain(domain, client, chain, on_update)

    try:
        return list(await asyncio.gather(*(one(d) for d in domains)))
    finally:
        if http is None:
            await client.aclose()


async def enrich_domain(domain: str, http: Http, collectors: list[Collector],
                        on_update: UpdateFn) -> DiscoveryResult:
    stages = stage_names(collectors)
    job = EnrichmentJob(domain=domain, status="running", stages=dict.fromkeys(stages, "pending"))

    def mark(stage: str, status: str) -> None:
        job.stages[stage] = status
        db.save_job(job)
        on_update(domain, stage, status)

    with structlog.contextvars.bound_contextvars(request_id=str(job.id), domain=domain):
        db.save_job(job)
        if is_demo_domain(domain):
            return await _replay(domain, job, stages, mark)

        f = Findings(domain=domain, website=f"https://{domain}/")
        for c in collectors:
            mark(c.name, "running")
            try:
                await c.collect(f, http)
                mark(c.name, "done")
            except (CollectorError, httpx.HTTPError) as e:
                job.errors.append(f"{c.name}: {e}")
                mark(c.name, f"error: {e}")
            except Exception as e:  # one broken collector must not sink the other stages
                log.exception("collector_failed", stage=c.name)
                job.errors.append(f"{c.name}: unexpected {type(e).__name__}")
                mark(c.name, "error: unexpected failure (see logs)")

        mark(SCORE, "running")
        existing = db.get_company_by_domain(domain)
        company = _score(to_company(f, existing, clean=not job.errors))
        db.save_company(company)
        if f.jobs:
            db.save_snapshot(domain, f.open_roles_by_country)
        job.company_id = company.id
        job.status = "partial" if job.errors else "done"
        job.finished_at = utcnow()
        mark(SCORE, "done")
        db.audit("enrich", "pipeline", f"{domain}: score {company.total_score:.0f}, "
                 f"{len(company.signals)} signals from {len(f.pages)} pages, {len(f.jobs)} jobs",
                 request_id=str(job.id))
        return DiscoveryResult(domain=domain, job=job, company=company, notes=f.notes)


def _score(c: Company) -> Company:
    return apply_score(c, load_config(get_settings().scoring_config), utcnow())


async def _replay(domain: str, job: EnrichmentJob, stages: list[str],
                  mark: Callable[[str, str], None]) -> DiscoveryResult:
    """Fictional .example domains replay the demo dataset offline, with stage-by-stage latency."""
    company = db.get_company_by_domain(domain) or _seed_company(domain)
    if company is None:
        job.status = "failed"
        job.errors.append("not in the demo dataset")
        for s in stages:
            mark(s, "skipped")
        return DiscoveryResult(domain=domain, job=job, notes=[
            "Fictional .example domains replay the demo dataset, and this one isn't in it."])
    for s in stages:
        mark(s, "running")
        await asyncio.sleep(get_settings().demo_stage_latency)
        if s == SCORE:
            company = _score(company)
            db.save_company(company)
            job.company_id, job.status, job.finished_at = company.id, "done", utcnow()
        mark(s, "done (demo replay)")
    return DiscoveryResult(domain=domain, job=job, company=company, notes=[
        "Fictional domain: replayed from the demo dataset. Nothing was fetched."])


def _seed_company(domain: str) -> Company | None:
    seed = load_seed(get_settings().seed_path, utcnow())
    return next((c for c in seed.companies if c.domain == domain), None)


def _signal_key(s: Signal) -> tuple[str, str, str]:
    return s.type, str(s.evidence_url), s.description


def merge_signals(old: list[Signal], new: list[Signal], clean: bool) -> list[Signal]:
    """Re-detected signals keep their id and first-seen date. Old event signals are kept; old
    state signals are dropped once a run with no stage errors no longer sees them."""
    previous = {_signal_key(s): s for s in old}
    merged = []
    for s in new:
        prev = previous.pop(_signal_key(s), None)
        merged.append(s if prev is None else s.model_copy(
            update={"id": prev.id, "detected_at": min(prev.detected_at, s.detected_at)}))
    merged += [s for s in previous.values() if s.type in EVENT_SIGNALS or not clean]
    return merged


def to_company(f: Findings, existing: Company | None, clean: bool) -> Company:
    """Findings win where they found something; otherwise keep what we already knew.
    shortcut: a company that closes every role keeps its old role counts until providers or a
    snapshot diff say otherwise."""
    old: dict[str, Any] = existing.model_dump() if existing else {}
    offices = set(f.office_countries) | ({f.hq_country} if f.hq_country else set())
    found: dict[str, Any] = {
        "name": f.name, "linkedin_company_url": f.linkedin_company_url,
        "hq_country": f.hq_country, "office_countries": sorted(offices),
        "employee_count": f.employee_count, "funding_stage": f.funding_stage,
        "last_funding_date": f.last_funding_date,
        "open_roles_by_country": f.open_roles_by_country,
        "detected_hr_stack": f.detected_hr_stack, "competitor_in_use": f.competitor_in_use,
    }
    data = old | {k: v for k, v in found.items() if v}
    data |= {"domain": f.domain, "website": f.website,
             "name": data.get("name") or f.domain.split(".")[0].title(),
             "signals": merge_signals(existing.signals if existing else [], f.signals, clean)}
    return Company.model_validate(data)
