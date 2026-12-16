"""People Data Labs (https://docs.peopledatalabs.com): person search and enrichment, v5.

Charged per record returned (search) and per match (enrichment); a 404 costs nothing.
personal_emails and recommended_personal_email are never read: personal data is out of scope.
"""

from __future__ import annotations

import json
from typing import Any

from deel_signal.core.http import Http
from deel_signal.core.models import Seniority
from deel_signal.providers._util import country_code, linkedin_url, text
from deel_signal.providers.base import RawContact, fv, raise_for_status

BASE = "https://api.peopledatalabs.com/v5"
COST_PER_RECORD = 0.28  # shortcut: list-price estimate per record/match; set from your contract
LEVELS: dict[Seniority, list[str]] = {"C-level": ["cxo", "owner"], "VP": ["vp"],
                                      "Director": ["director"], "Manager": ["manager"],
                                      "IC": ["senior"]}


class Pdl:
    name = "pdl"
    label = "People Data Labs"

    def __init__(self, api_key: str, http: Http) -> None:
        self._key = api_key
        self._http = http
        self.spent = 0.0

    def cost_per_call(self) -> float:
        return COST_PER_RECORD

    async def _get(self, path: str, params: dict[str, str]) -> dict[str, Any] | None:
        r = await self._http.get(f"{BASE}/{path}", source=self.name,
                                 params=params | {"titlecase": "true"},
                                 headers={"X-Api-Key": self._key})
        if r.status == 404:  # no match / end of results; not charged
            return None
        raise_for_status(r, self.label)
        data = r.json()
        return data if isinstance(data, dict) else None

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]:
        query = {"bool": {
            "must": [{"term": {"job_company_website": domain}},
                     {"terms": {"job_title_levels": [v for s in seniorities for v in LEVELS[s]]}}],
            "should": [{"match_phrase": {"job_title": t.lower()}} for t in titles],
            "minimum_should_match": 1,
        }}
        data = await self._get("person/search", {"query": json.dumps(query), "size": str(limit)})
        people = (data or {}).get("data") or []
        self.spent += COST_PER_RECORD * len(people)
        return [parse_person(p, domain, 0.8) for p in people if isinstance(p, dict)]

    async def enrich_person(self, raw: RawContact) -> RawContact:
        params = {"min_likelihood": "6"}
        if raw.linkedin_url:
            params["profile"] = raw.linkedin_url.value
        else:
            params |= {"name": raw.full_name, "company": raw.domain}
        data = await self._get("person/enrich", params)
        if not data or not isinstance(data.get("data"), dict):
            return RawContact(full_name=raw.full_name, domain=raw.domain)
        self.spent += COST_PER_RECORD
        likelihood = data.get("likelihood")
        return parse_person(data["data"], raw.domain,
                            (likelihood if isinstance(likelihood, int) else 6) / 10)


def parse_person(p: dict[str, Any], domain: str, confidence: float) -> RawContact:
    email, mobile = text(p.get("work_email")), text(p.get("mobile_phone"))
    others = [n for n in p.get("phone_numbers") or [] if text(n)]
    li = linkedin_url(p.get("linkedin_url"))
    phone = (fv(mobile, "pdl", confidence, label="mobile") if mobile
             else fv(others[0], "pdl", confidence * 0.8) if others else None)
    return RawContact(
        full_name=text(p.get("full_name")) or "", title=text(p.get("job_title")) or "",
        domain=domain, location_country=country_code(text(p.get("location_country"))),
        work_email=fv(email, "pdl", confidence * 0.9) if email else None,
        business_phone=phone,
        linkedin_url=fv(li, "pdl", min(0.97, confidence + 0.1)) if li else None,
        seen_by=["pdl"],
    )
