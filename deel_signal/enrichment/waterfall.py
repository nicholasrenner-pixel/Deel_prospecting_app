"""Waterfall enrichment: find the right people at an account, then fill their contact fields.

1. Search providers in order until there are enough candidates; the company's own team page
   seeds the list too. People whose title isn't a Deel buyer persona are dropped.
2. Best personas first, ask the next provider only for people who still have a field below its
   confidence threshold. Fields already known from an earlier run count, so re-runs are cheap.
A provider that errors (bad key, quota) is reported once and skipped for the rest of the account.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from deel_signal.core.dedupe import CONTACT_FIELDS, merge_fields, same_person
from deel_signal.core.scoring import ScoringConfig
from deel_signal.enrichment.personas import (
    SEARCH_SENIORITIES,
    classify_persona,
    search_titles,
    seniority_of,
)
from deel_signal.providers.base import ContactProvider, ProviderError, RawContact
from deel_signal.providers.registry import ProvidersConfig


class WaterfallResult(BaseModel):
    people: list[RawContact]
    cost_usd: float
    calls: dict[str, int]
    errors: list[str]


def missing_fields(r: RawContact, thresholds: dict[str, float]) -> list[str]:
    return [f for f in CONTACT_FIELDS
            if (v := getattr(r, f)) is None or v.confidence < thresholds.get(f, 0.8)]


def _absorb(people: list[RawContact], new: RawContact) -> None:
    if not new.full_name.strip():
        return
    match = next((p for p in people if same_person(p.full_name, new.full_name)), None)
    if match is None:
        people.append(new)
        return
    merge_fields(match, new)
    match.title = match.title or new.title
    match.location_country = match.location_country or new.location_country
    match.refs |= new.refs
    match.seen_by = sorted(set(match.seen_by) | set(new.seen_by))


def _priority(r: RawContact, scoring: ScoringConfig) -> float:
    persona = classify_persona(r.title)
    k = scoring.contact
    return k.persona_priority.get(persona, 0) * k.seniority.get(seniority_of(r.title), 0.5) \
        if persona else 0.0


async def run_waterfall(domain: str, employee_count: int | None,
                        providers: list[ContactProvider], cfg: ProvidersConfig,
                        scoring: ScoringConfig, known: list[RawContact] | None = None,
                        exclude: Callable[[RawContact], bool] | None = None,
                        ) -> WaterfallResult:
    """exclude: people never to enrich (the suppression list), checked before any spend."""
    titles = search_titles(employee_count, scoring.contact.small_company_max)
    calls: dict[str, int] = {}
    errors: list[str] = []
    alive = list(providers)
    people: list[RawContact] = [r.model_copy(deep=True) for r in known or []
                                if classify_persona(r.title)]

    def fail(p: ContactProvider, e: ProviderError, left: int) -> None:
        errors.append(f"{e}: skipped it for {left} remaining contact(s) at this account.")
        alive.remove(p)

    for p in providers:
        if sum(classify_persona(r.title) is not None for r in people) >= cfg.max_contacts * 2:
            break
        try:
            calls[p.name] = calls.get(p.name, 0) + 1
            found = await p.search_people(domain, titles, SEARCH_SENIORITIES, cfg.max_contacts)
        except ProviderError as e:
            fail(p, e, cfg.max_contacts)
            continue
        for r in found:
            _absorb(people, r)

    people = sorted((r for r in people if classify_persona(r.title)
                     and not (exclude and exclude(r))),
                    key=lambda r: -_priority(r, scoring))[: cfg.max_contacts]
    for i, r in enumerate(people):
        for p in list(alive):
            if not missing_fields(r, cfg.thresholds):
                break
            if p.name in r.seen_by:
                continue
            try:
                calls[p.name] = calls.get(p.name, 0) + 1
                extra = await p.enrich_person(r)
            except ProviderError as e:
                fail(p, e, len(people) - i)
                continue
            _absorb([r], extra.model_copy(update={"full_name": r.full_name}))
            r.seen_by = sorted(set(r.seen_by) | {p.name})

    return WaterfallResult(people=people, cost_usd=round(sum(p.spent for p in providers), 2),
                           calls=calls, errors=errors)
