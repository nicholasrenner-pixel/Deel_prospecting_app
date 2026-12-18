"""Hunter.io (https://hunter.io/api-documentation/v2): domain search, email finder, verifier.

The key goes in the X-API-KEY header (Hunter asks to keep it out of URLs). Hunter answers 403
when rate limited and 429 when the monthly quota is used up.
"""

from __future__ import annotations

from typing import Any

from deel_signal.core.compliance import add_suppression
from deel_signal.core.http import Http
from deel_signal.core.models import Persona, Seniority, VerifyStatus
from deel_signal.enrichment.personas import classify_persona
from deel_signal.providers._util import linkedin_url, text
from deel_signal.providers.base import RawContact, fv, raise_for_status

BASE = "https://api.hunter.io/v2"
COST_PER_CALL = 0.03  # shortcut: list-price estimate per search/verification; set from contract
DEPARTMENT: dict[Persona, str] = {
    "CHRO/VP People": "hr", "People Ops": "hr", "Talent/Recruiting": "hr",
    "CFO/Finance": "finance", "Founder/CEO": "executive", "IT": "it",
}
SENIORITY: dict[Seniority, str] = {"C-level": "executive", "VP": "executive",
                                   "Director": "senior", "Manager": "senior", "IC": "junior"}
# "webmail" means a personal mailbox (gmail and the like): never kept, so it maps to nothing.
STATUS: dict[str, VerifyStatus] = {"valid": "valid", "accept_all": "risky", "unknown": "risky",
                                   "invalid": "invalid", "disposable": "invalid"}


class Hunter:
    name = "hunter"
    label = "Hunter"

    def __init__(self, api_key: str, http: Http) -> None:
        self._key = api_key
        self._http = http
        self.spent = 0.0

    def cost_per_call(self) -> float:
        return COST_PER_CALL

    async def _get(self, path: str, params: dict[str, str]) -> tuple[int, dict[str, Any]]:
        r = await self._http.get(f"{BASE}/{path}", source=self.name, params=params,
                                 headers={"X-API-KEY": self._key})
        if r.status == 451:  # the person asked Hunter to stop processing their data
            _opted_out(params)
            return 451, {}
        raise_for_status(r, self.label)
        data = r.json().get("data") if r.status in (200, 202) else None
        return r.status, data if isinstance(data, dict) else {}

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]:
        departments = sorted({DEPARTMENT[p] for t in titles if (p := classify_persona(t))})
        _, data = await self._get("domain-search", {
            "domain": domain, "type": "personal", "limit": str(min(10, limit * 2)),
            "department": ",".join(departments),
            "seniority": ",".join(sorted({SENIORITY[s] for s in seniorities})),
        })
        emails = data.get("emails") or []
        if emails:  # a query is only counted when it returns something
            self.spent += COST_PER_CALL
        return [raw for e in emails if (raw := parse_email(e, domain))]

    async def enrich_person(self, raw: RawContact) -> RawContact:
        _, d = await self._get("email-finder", {"domain": raw.domain, "full_name": raw.full_name})
        email = text(d.get("email"))
        if not email:  # no charge when nothing is found
            return RawContact(full_name=raw.full_name, domain=raw.domain)
        self.spent += COST_PER_CALL
        score = d.get("score") if isinstance(d.get("score"), int) else 50
        return _contact(raw.full_name, text(d.get("position")) or "", raw.domain, email,
                        score, (d.get("verification") or {}).get("status"),
                        d.get("linkedin_url"), d.get("phone_number"), None)

    async def verify_email(self, email: str) -> VerifyStatus | None:
        status, d = await self._get("email-verifier", {"email": email})
        if status == 202:  # still checking after 20 s; leave it unverified
            return None
        self.spent += COST_PER_CALL
        return STATUS.get(str(d.get("status")))


def _opted_out(params: dict[str, str]) -> None:
    """Honor a Hunter opt-out everywhere: the person goes on our suppression list."""
    reason = "Opted out at Hunter (HTTP 451)"
    if email := params.get("email"):
        add_suppression("email", email, reason)
    elif (name := params.get("full_name")) and (domain := params.get("domain")):
        add_suppression("person", f"{name} @ {domain}", reason)


def parse_email(e: dict[str, Any], domain: str) -> RawContact | None:
    name = " ".join(filter(None, [text(e.get("first_name")), text(e.get("last_name"))]))
    email = text(e.get("value"))
    if not name or not email:  # generic inboxes (info@, jobs@) are not people
        return None
    sources = e.get("sources") or []
    found_on = text(sources[0].get("uri")) if sources and isinstance(sources[0], dict) else None
    return _contact(name, text(e.get("position")) or "", domain, email, e.get("confidence"),
                    (e.get("verification") or {}).get("status"), e.get("linkedin"),
                    e.get("phone_number"), found_on)


def _contact(name: str, title: str, domain: str, email: str, score: object, status: object,
             linkedin: object, phone: object, found_on: str | None) -> RawContact:
    verdict = STATUS.get(str(status))
    keep = str(status) != "webmail"
    li, number = linkedin_url(linkedin), text(phone)
    conf = (score if isinstance(score, int | float) else 50) / 100
    return RawContact(
        full_name=name, title=title, domain=domain, seen_by=["hunter"],
        work_email=fv(email, "hunter", conf, status=verdict, source_url=found_on)
        if keep else None,
        linkedin_url=fv(li, "hunter", 0.7) if li else None,
        business_phone=fv(number, "hunter", 0.5) if number else None,  # Hunter gives no line type
    )
