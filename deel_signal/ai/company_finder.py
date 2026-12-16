"""ICP company search through Claude's web search: finds real companies on the open web, then
keeps only domains that pass the same checks as a pasted list.

Sonnet does the searching; with ANTHROPIC_ADVISOR_MODEL set, it can ask a stronger model
(Opus) once for a plan or a course correction, billed at that model's rates. Only company facts
come back: the prompt forbids people's names and contact details, and the tool schema has no
field for them.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import structlog

from deel_signal.ai.llm import AiError, _api_error, cost, make_client, render
from deel_signal.collectors.locations import US_STATES
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import canonical_domain, is_demo_domain
from deel_signal.core.http import BLOCKED_DOMAINS, is_blocked
from deel_signal.core.scoring import country_name
from deel_signal.providers.base import CompanyHit, IcpFilters

if TYPE_CHECKING:
    import anthropic

log = structlog.get_logger()

PROMPT = "company_search.v1.jinja"
ADVISOR_BETA = "advisor-tool-2026-03-01"
SEARCH_PRICE = 0.01  # USD per web search ($10 per 1,000), on top of tokens
MAX_SEARCHES = 8
MAX_REQUESTS = 6  # the first request, pause_turn resumes and one nudge to submit
# Directories, media and job boards: a company found there must be given by its own domain.
NOT_COMPANY_SITES = (
    *BLOCKED_DOMAINS, "crunchbase.com", "wikipedia.org", "glassdoor.com", "indeed.com",
    "builtin.com", "g2.com", "zoominfo.com", "pitchbook.com", "bloomberg.com", "forbes.com",
    "techcrunch.com", "ycombinator.com", "wellfound.com", "angel.co", "craft.co", "owler.com",
    "dnb.com", "inc.com", "businesswire.com", "prnewswire.com", "greenhouse.io", "lever.co",
    "ashbyhq.com", "facebook.com", "x.com", "twitter.com", "github.com", "medium.com",
)
SUBMIT_TOOL: dict[str, Any] = {
    "name": "submit_companies",
    "description": "Submit the companies found, once, at the end. An empty list if none fit.",
    "strict": True,
    "input_schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["companies"],
        "properties": {"companies": {"type": "array", "items": {
            "type": "object",
            "additionalProperties": False,
            "required": ["name", "domain", "hq_country", "hq_state", "employee_estimate",
                         "industry", "reason", "evidence_url"],
            "properties": {
                "name": {"type": "string"},
                "domain": {"type": "string", "description": "The company's own website domain"},
                "hq_country": {"type": "string", "description": "ISO 3166 alpha-2, e.g. US"},
                "hq_state": {"type": "string",
                             "description": "US state code of the HQ (e.g. CA); empty if not US"},
                "employee_estimate": {"type": ["integer", "null"]},
                "industry": {"type": "string"},
                "reason": {"type": "string", "description": "One sentence: why it fits"},
                "evidence_url": {"type": "string", "description": "The page that shows it"},
            },
        }}},
    },
}
NUDGE = ("Call submit_companies now with the companies you have confirmed (an empty list if "
         "none fit). Don't search again.")


class ClaudeCompanySearch:
    name = "claude_web_search"
    label = "Claude web search"

    def __init__(self, client: anthropic.Anthropic | None = None) -> None:
        self.client = client
        self.spent = 0.0

    async def search_companies(self, filters: IcpFilters) -> list[CompanyHit]:
        return await asyncio.to_thread(self._search, filters)

    def _search(self, filters: IcpFilters) -> list[CompanyHit]:
        import anthropic

        s = get_settings()
        client = self.client or make_client()
        market = s.market or (filters.hq_countries[0] if len(filters.hq_countries) == 1 else None)
        search: dict[str, Any] = {"type": "web_search_20260318", "name": "web_search",
                                  "max_uses": MAX_SEARCHES,
                                  "blocked_domains": list(BLOCKED_DOMAINS)}
        if market:
            search["user_location"] = {"type": "approximate", "country": market}
        tools: list[Any] = [search, SUBMIT_TOOL]
        betas: list[str] = []
        if s.anthropic_advisor_model:
            tools.append({"type": "advisor_20260301", "name": "advisor",
                          "model": s.anthropic_advisor_model, "max_uses": 1, "max_tokens": 2048})
            betas.append(ADVISOR_BETA)
        prompt = render(PROMPT, f=filters, market=market and country_name(market),
                        countries=[country_name(c) for c in filters.hq_countries],
                        advisor=bool(s.anthropic_advisor_model))
        messages: list[Any] = [{"role": "user", "content": prompt}]
        container: str | None = None
        searches = 0
        nudged = False
        for _ in range(MAX_REQUESTS):
            try:
                r = client.beta.messages.create(
                    model=s.anthropic_model, max_tokens=16000, messages=messages, tools=tools,
                    tool_choice={"type": "auto"},  # forced choice 400s on Sonnet 5.5
                    output_config={"effort": "medium"},  # research needs more than drafts' low
                    betas=betas, container=container or anthropic.omit)
            except anthropic.APIError as e:
                raise AiError(_api_error(e, s.anthropic_model)) from e
            self.spent += _cost(r)
            searches += _searches(r)
            container = r.container.id if r.container else container
            if r.stop_reason == "refusal":
                raise AiError("Claude declined this search. Try different industries.")
            call = next((b for b in r.content
                         if b.type == "tool_use" and b.name == "submit_companies"), None)
            if call is not None:
                found: Any = call.input  # strict tool: matches SUBMIT_TOOL's schema
                hits = _valid(found.get("companies", []), market, filters.limit)
                db.audit("ai_search", "anthropic",
                         f"ICP web search: {searches} searches, {len(hits)} companies kept, "
                         f"${self.spent:.3f}", request_id=r._request_id)
                return hits
            messages.append({"role": "assistant", "content": r.content})
            if r.stop_reason == "pause_turn":
                continue  # a server tool is still running: resend unchanged to let it finish
            if nudged or r.stop_reason == "max_tokens":
                break
            messages.append({"role": "user", "content": NUDGE})
            nudged = True
        raise AiError("Claude finished without returning a company list. Try again.")


def _cost(r: Any) -> float:
    """Executor tokens at its rates, advisor tokens at the advisor's, plus $0.01 per search."""
    u = r.usage
    total = cost(r.model, {"input": u.input_tokens,
                           "cache_write": u.cache_creation_input_tokens or 0,
                           "cache_read": u.cache_read_input_tokens or 0,
                           "output": u.output_tokens})
    for it in u.iterations or []:
        if it.type == "advisor_message":
            total += cost(it.model, {"input": it.input_tokens,
                                     "cache_write": it.cache_creation_input_tokens or 0,
                                     "cache_read": it.cache_read_input_tokens or 0,
                                     "output": it.output_tokens})
    return total + _searches(r) * SEARCH_PRICE


def _searches(r: Any) -> int:
    return r.usage.server_tool_use.web_search_requests if r.usage.server_tool_use else 0


def _valid(found: list[dict[str, Any]], market: str | None, limit: int) -> list[CompanyHit]:
    """The model's list is a lead, not a fact: drop anything that isn't a company's own domain
    in the market, and duplicates."""
    hits: dict[str, CompanyHit] = {}
    for c in found:
        try:
            domain = canonical_domain(str(c.get("domain", "")))
        except ValueError:
            continue
        hq = str(c.get("hq_country", "")).strip().upper()[:2] or None
        if (is_blocked(domain) or is_demo_domain(domain) or domain in hits
                or any(domain == d or domain.endswith("." + d) for d in NOT_COMPANY_SITES)
                or (market and hq != market)):
            log.info("company_search_dropped", domain=domain, hq=hq)
            continue
        state = str(c.get("hq_state", "")).strip().upper()
        evidence = str(c.get("evidence_url", ""))
        if not evidence.startswith("https://") or is_blocked(urlparse(evidence).hostname or ""):
            evidence = ""
        hits[domain] = CompanyHit(
            domain=domain, name=str(c.get("name") or domain), hq_country=hq,
            hq_state=state if hq == "US" and state in US_STATES else None,
            employee_count=c.get("employee_estimate"), industry=c.get("industry") or None,
            reason=str(c.get("reason", "")),
            evidence_url=evidence or None,
            source="claude_web_search")
    return list(hits.values())[:limit]
