"""Runs each domain through the collectors, the contact-provider waterfall and verification,
then scores the account and its contacts.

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
from deel_signal.core.compliance import Suppression, field_sources, lawful_basis, region_rule
from deel_signal.core.config import Settings, get_settings
from deel_signal.core.dedupe import is_demo_domain, merge_fields, same_person
from deel_signal.core.http import Http
from deel_signal.core.models import Company, Contact, EnrichmentJob, Signal, utcnow
from deel_signal.core.scoring import (
    ScoringConfig,
    active_config,
    apply_score,
    contact_score,
    country_name,
)
from deel_signal.enrichment.email_verify import verify_email
from deel_signal.enrichment.personas import classify_persona, seniority_of
from deel_signal.enrichment.phone_normalize import normalize_phone
from deel_signal.enrichment.waterfall import run_waterfall
from deel_signal.providers.base import EmailVerifier, ProviderError, RawContact, fv
from deel_signal.providers.registry import active_providers_config, providers_for
from deel_signal.seed import load_seed

log = structlog.get_logger()
UpdateFn = Callable[[str, str, str], None]  # (domain, stage, status)
PROVIDERS, VERIFY, SCORE = "providers", "verify", "score"
# Events stay true once they happened; state signals (hiring footprint, stack) are replaced.
EVENT_SIGNALS = {"funding", "hr_leader_hired", "compliance_event", "headcount_growth"}


def default_collectors(settings: Settings) -> list[Collector]:
    """The collector registry. Order matters: later collectors read earlier findings."""
    return [WebsiteCollector(settings.crawl_max_pages), AtsJobsCollector(), NewsCollector(),
            TechStackCollector()]


def stage_names(collectors: list[Collector]) -> list[str]:
    return [c.name for c in collectors] + [PROVIDERS, VERIFY, SCORE]


class DiscoveryResult(BaseModel):
    domain: str
    job: EnrichmentJob
    company: Company | None = None
    notes: list[str] = []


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
    hq_hints: dict[str, str] | None = None,
) -> list[DiscoveryResult]:
    """hq_hints: HQs a company search already found, as ISO 3166 codes ("US" or "US-CA"). A
    hint is the starting HQ; collectors only fill the HQ in when it is still unknown."""
    settings = get_settings()
    check_crawler_contact(settings, domains)
    chain = collectors if collectors is not None else default_collectors(settings)
    client = http or Http(settings.user_agent, settings.crawl_seconds_per_request)
    limit = asyncio.Semaphore(settings.max_concurrent_domains)

    async def one(domain: str) -> DiscoveryResult:
        async with limit:
            return await enrich_domain(domain, client, chain, on_update,
                                       (hq_hints or {}).get(domain))

    try:
        return list(await asyncio.gather(*(one(d) for d in domains)))
    finally:
        if http is None:
            await client.aclose()


async def enrich_domain(domain: str, http: Http, collectors: list[Collector],
                        on_update: UpdateFn, hq_hint: str | None = None) -> DiscoveryResult:
    stages = stage_names(collectors)
    job = EnrichmentJob(domain=domain, status="running", stages=dict.fromkeys(stages, "pending"))

    def mark(stage: str, status: str) -> None:
        job.stages[stage] = status
        db.save_job(job)
        on_update(domain, stage, status)

    with structlog.contextvars.bound_contextvars(request_id=str(job.id), domain=domain):
        db.save_job(job)
        country, _, state = (hq_hint or "").partition("-")
        f = Findings(domain=domain, website=f"https://{domain}/", hq_country=country or None,
                     hq_state=state if country == "US" and state else None)
        if is_demo_domain(domain):
            company = await _replay(domain, job, [c.name for c in collectors], mark)
            if company is None:
                for s in stages:
                    mark(s, "skipped")
                return DiscoveryResult(domain=domain, job=job, notes=[
                    "Fictional .example domains replay the demo dataset, and this one isn't "
                    "in it."])
            f.notes.append("Fictional domain: collectors replayed from the demo dataset and "
                           "contacts came from mock providers. Nothing was fetched.")
        else:
            await _collect(f, http, collectors, job, mark)
            company = to_company(f, db.get_company_by_domain(domain), clean=not job.errors)

        if not get_settings().in_market(company.hq_country):
            return _out_of_market(company, job, mark, f.notes)

        people, notes = await _find_contacts(company, f, http, job, mark)
        f.notes += notes

        mark(SCORE, "running")
        company = _score(company)
        db.save_company(company)
        if f.jobs:
            db.save_snapshot(domain, f.open_roles_by_country)
        contacts = save_people(people, company, active_config())
        job.company_id = company.id
        job.status = "partial" if job.errors else "done"
        job.finished_at = utcnow()
        mark(SCORE, f"done: {company.total_score:.0f}/100")
        db.audit("enrich", "pipeline", f"{domain}: score {company.total_score:.0f}, "
                 f"{len(company.signals)} signals, {len(f.jobs)} jobs, {len(contacts)} contacts, "
                 f"${job.cost_usd:.2f} on data", request_id=str(job.id))
        return DiscoveryResult(domain=domain, job=job, company=company, notes=f.notes)


def _out_of_market(company: Company, job: EnrichmentJob, mark: Callable[[str, str], None],
                   notes: list[str]) -> DiscoveryResult:
    """Outside ONLY_HQ_COUNTRY: stop before any contact lookup is paid for, and store nothing."""
    market = country_name(get_settings().market or "")
    where = (f"is headquartered in {country_name(company.hq_country)}" if company.hq_country
             else "doesn't publish its headquarters")
    note = (f"Skipped: {company.domain} {where}, and only companies headquartered in {market} "
            "are prospected (ONLY_HQ_COUNTRY in .env). No contacts were looked up and nothing "
            "was saved.")
    for stage in (PROVIDERS, VERIFY):
        mark(stage, "skipped")
    job.status = "done"
    job.finished_at = utcnow()
    mark(SCORE, f"skipped: HQ outside {market}")
    hq = company.hq_country or "unknown"
    db.audit("enrich", "pipeline", f"{company.domain}: skipped, HQ {hq} is outside {market}",
             request_id=str(job.id))
    return DiscoveryResult(domain=company.domain, job=job, notes=[*notes, note])


async def _collect(f: Findings, http: Http, collectors: list[Collector], job: EnrichmentJob,
                   mark: Callable[[str, str], None]) -> None:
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


async def _find_contacts(company: Company, f: Findings, http: Http, job: EnrichmentJob,
                         mark: Callable[[str, str], None]) -> tuple[list[RawContact], list[str]]:
    """Providers stage (waterfall) then verify stage (email checks, E.164 phones)."""
    pcfg = active_providers_config()
    providers = providers_for(company.domain, http, pcfg.order)
    sup = Suppression.load()
    mark(PROVIDERS, "running")
    if company.domain in sup.domains:
        mark(PROVIDERS, "skipped: domain is on the suppression list")
        mark(VERIFY, "skipped")
        return [], [f"{company.domain} is on the suppression list, so no contacts were looked up."]
    listed = [RawContact(full_name=p.name, title=p.title, domain=company.domain,
                         listed_on=fv(p.source_url, "company_website", 0.9,
                                      source_url=p.source_url))
              for p in f.people]  # named on the company's own team page; providers fill the rest
    if not providers:
        mark(PROVIDERS, f"skipped: no licensed provider configured ({len(listed)} named on the "
                        "company's site)")
        mark(VERIFY, "skipped")
        return listed, ["No licensed contact provider is configured, so emails and phone numbers "
                        "are not available from licensed sources. Leaders the company names on "
                        "its own site are saved with name and title only. Add a provider key in "
                        ".env (see Settings)."]
    known = [contact_to_raw(c, company.domain) for c in db.list_contacts(company.id)] + listed
    result = await run_waterfall(
        company.domain, company.employee_count, providers, pcfg, active_config(), known,
        exclude=lambda r: sup.reason(r.full_name, company.domain,
                                     r.work_email.value if r.work_email else None) is not None)
    job.errors += result.errors
    mark(PROVIDERS, f"done: {len(result.people)} people, ${result.cost_usd:.2f}")

    mark(VERIFY, "running")
    verifier = next((p for p in providers if p.name in ("hunter", "mock_hunter")
                     and isinstance(p, EmailVerifier)), None)
    for i, r in enumerate(result.people):
        if r.work_email:
            try:
                r.work_email = await verify_email(r.work_email, verifier)
            except ProviderError as e:
                job.errors.append(f"{e}: skipped email verification for "
                                  f"{len(result.people) - i} contact(s).")
                verifier = None
                r.work_email = await verify_email(r.work_email)
        if r.business_phone:
            r.business_phone = normalize_phone(r.business_phone,
                                               r.location_country or company.hq_country)
    job.cost_usd = round(job.cost_usd + sum(p.spent for p in providers), 2)
    emails = [r.work_email for r in result.people if r.work_email]
    mark(VERIFY, f"done: {sum(e.status == 'valid' for e in emails)} of {len(emails)} emails "
                 "valid")
    return result.people, []


def contact_to_raw(c: Contact, domain: str) -> RawContact:
    return RawContact(full_name=c.full_name, title=c.title, domain=domain,
                      location_country=c.location_country, work_email=c.work_email,
                      business_phone=c.business_phone, linkedin_url=c.linkedin_url,
                      listed_on=c.listed_on, field_history=c.field_history)


def save_people(people: list[RawContact], company: Company, cfg: ScoringConfig) -> list[Contact]:
    """Merge into the stored contacts (same person = same name key or fuzzy match >= 90), score,
    save. A stored contact keeps its persona and title; its fields go to the most confident."""
    existing = db.list_contacts(company.id)
    sup = Suppression.load()
    saved = []
    for r in people:
        persona = classify_persona(r.title)
        email = r.work_email.value if r.work_email else None
        if persona is None or sup.reason(r.full_name, company.domain, email):
            continue  # never store a suppressed person, even what a provider just returned
        match = next((c for c in existing if same_person(c.full_name, r.full_name)), None)
        if match is None:
            country = r.location_country or company.hq_country
            rule = region_rule(country)
            match = Contact(company_id=company.id, full_name=r.full_name, title=r.title,
                            persona=persona, seniority=seniority_of(r.title),
                            location_country=country, region_rule=rule)
            existing.append(match)
        merge_fields(match, r)
        match.listed_on = match.listed_on or r.listed_on
        match.lawful_basis = lawful_basis(match.region_rule, field_sources(match))
        match.contact_score = contact_score(match, cfg, company.employee_count)
        db.save_contact(match)
        saved.append(match)
    return saved


def _score(c: Company) -> Company:
    return apply_score(c, active_config(), utcnow(), db.get_state(c.domain))


async def _replay(domain: str, job: EnrichmentJob, stages: list[str],
                  mark: Callable[[str, str], None]) -> Company | None:
    """Fictional .example domains replay the collector stages from the demo dataset, with
    stage-by-stage latency, so the progress board looks like a real run."""
    company = db.get_company_by_domain(domain) or _seed_company(domain)
    if company is None:
        job.status = "failed"
        job.errors.append("not in the demo dataset")
        return None
    for s in stages:
        mark(s, "running")
        await asyncio.sleep(get_settings().demo_stage_latency)
        mark(s, "done (demo replay)")
    return company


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
        "name": f.name, "logo_url": f.logo_url, "linkedin_company_url": f.linkedin_company_url,
        "hq_country": f.hq_country, "hq_state": f.hq_state, "office_countries": sorted(offices),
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
