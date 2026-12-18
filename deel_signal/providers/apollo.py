"""Apollo.io (https://docs.apollo.io): people search, people match, organization search.

Search is free but hides last names and emails, so each person found is matched (1 credit).
shortcut: phone reveal needs a public webhook or polling at 8 credits a mobile; not wired, so
Apollo supplies no phones here. PDL and Hunter do.
"""

from __future__ import annotations

from typing import Any

from deel_signal.core.http import Http, Params
from deel_signal.core.models import Seniority, VerifyStatus
from deel_signal.providers._util import country_code, linkedin_url, text
from deel_signal.providers.base import (
    CompanyHit,
    IcpFilters,
    RawContact,
    fv,
    raise_for_status,
)

BASE = "https://api.apollo.io/api/v1"
COST_PER_CREDIT = 0.05  # shortcut: list-price estimate per credit; set from your contract
SENIORITY: dict[Seniority, list[str]] = {
    "C-level": ["c_suite", "founder", "owner"], "VP": ["vp"], "Director": ["director", "head"],
    "Manager": ["manager"], "IC": ["senior"],
}
EMAIL_STATUS: dict[str, VerifyStatus] = {  # "unavailable" means no email at all
    "verified": "valid", "unverified": "risky", "guessed": "risky", "likely to engage": "risky",
    "extrapolated": "risky",
}


class Apollo:
    name = "apollo"
    label = "Apollo"

    def __init__(self, api_key: str, http: Http) -> None:
        self._key = api_key
        self._http = http
        self.spent = 0.0

    def cost_per_call(self) -> float:
        return COST_PER_CREDIT

    async def _post(self, path: str, params: Params) -> dict[str, Any]:
        r = await self._http.post(f"{BASE}/{path}", source=self.name, params=params,
                                  headers={"x-api-key": self._key, "Cache-Control": "no-cache"})
        raise_for_status(r, self.label)
        data = r.json() if r.status == 200 else {}
        return data if isinstance(data, dict) else {}

    async def check_key(self) -> tuple[bool, str]:
        """Free: Apollo's auth health check. (True, '') when the key works."""
        r = await self._http.get(f"{BASE}/auth/health", source=self.name,
                                 headers={"x-api-key": self._key})
        ok = r.status == 200 and isinstance(r.json(), dict) and bool(r.json().get("is_logged_in"))
        return ok, "" if ok else f"Apollo answered HTTP {r.status}."

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]:
        params = [("q_organization_domains_list[]", domain), ("include_similar_titles", "true"),
                  ("page", "1"), ("per_page", str(min(100, limit * 2)))]
        params += [("person_titles[]", t) for t in titles]
        params += [("person_seniorities[]", v) for s in seniorities for v in SENIORITY[s]]
        found = (await self._post("mixed_people/api_search", params)).get("people") or []
        out = []
        for p in found[:limit]:
            if p.get("id") and (raw := await self._match([("id", str(p["id"]))], domain)):
                out.append(raw)
        return out

    async def enrich_person(self, raw: RawContact) -> RawContact:
        if ref := raw.refs.get(self.name):
            params = [("id", ref)]
        else:
            params = [("name", raw.full_name), ("domain", raw.domain)]
            if raw.linkedin_url:
                params.append(("linkedin_url", raw.linkedin_url.value))
        return await self._match(params, raw.domain) or RawContact(full_name=raw.full_name,
                                                                   domain=raw.domain)

    async def _match(self, params: list[tuple[str, str]], domain: str) -> RawContact | None:
        params = [*params, ("reveal_personal_emails", "false"), ("reveal_phone_number", "false")]
        p = (await self._post("people/match", params)).get("person")
        if not isinstance(p, dict) or p.get("match_confidence") in ("low", "none"):
            return None
        self.spent += COST_PER_CREDIT
        return parse_person(p, domain)

    async def search_companies(self, filters: IcpFilters) -> list[CompanyHit]:
        params = [("organization_num_employees_ranges[]",
                   f"{filters.employee_min},{filters.employee_max}"),
                  ("page", "1"), ("per_page", str(min(100, filters.limit)))]
        params += [("organization_locations[]", c) for c in filters.hq_countries]
        params += [("q_organization_keyword_tags[]", i.lower()) for i in filters.industries]
        data = await self._post("mixed_companies/search", params)
        self.spent += COST_PER_CREDIT  # 1 credit per page
        return [hit for o in data.get("organizations") or [] if (hit := parse_org(o))]


def parse_person(p: dict[str, Any], domain: str) -> RawContact:
    name = text(p.get("name")) or " ".join(
        filter(None, [text(p.get("first_name")), text(p.get("last_name"))]))
    email, status = text(p.get("email")), EMAIL_STATUS.get(str(p.get("email_status")))
    li = linkedin_url(p.get("linkedin_url"))
    return RawContact(
        full_name=name, title=text(p.get("title")) or "", domain=domain,
        location_country=country_code(text(p.get("country"))),
        work_email=fv(email, "apollo", 0.9 if status == "valid" else 0.6, status=status)
        if email and status else None,
        linkedin_url=fv(li, "apollo", 0.85) if li else None,
        refs={"apollo": str(p["id"])} if p.get("id") else {}, seen_by=["apollo"],
    )


def parse_org(o: dict[str, Any]) -> CompanyHit | None:
    from deel_signal.core.dedupe import canonical_domain

    site = text(o.get("primary_domain")) or text(o.get("website_url"))
    if not site:
        return None
    try:
        domain = canonical_domain(site)
    except ValueError:
        return None
    count = o.get("estimated_num_employees")
    return CompanyHit(domain=domain, name=text(o.get("name")) or domain,
                      employee_count=count if isinstance(count, int) else None,
                      industry=text(o.get("industry")), hq_country=country_code(
                          text(o.get("country"))), source="apollo")
