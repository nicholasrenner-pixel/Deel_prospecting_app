"""Phase 4: dedupe, verification, provider adapters (respx, shapes from their public docs),
the waterfall's stop rules and cost, and the compliance guards."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx

from deel_signal.core import db
from deel_signal.core.dedupe import merge_fields, person_key, same_person
from deel_signal.core.http import Http
from deel_signal.core.models import FieldValue, Seniority, VerifyStatus, utcnow
from deel_signal.core.scoring import active_config
from deel_signal.enrichment import email_verify
from deel_signal.enrichment.email_verify import syntax_ok, verify_email
from deel_signal.enrichment.phone_normalize import normalize_phone
from deel_signal.enrichment.waterfall import run_waterfall
from deel_signal.providers.apollo import Apollo
from deel_signal.providers.base import ProviderError, RawContact, fv
from deel_signal.providers.hunter import Hunter
from deel_signal.providers.mock import MockProvider
from deel_signal.providers.pdl import Pdl
from deel_signal.providers.registry import ProvidersConfig, active_providers_config


def field(value: str, conf: float, source: str = "x", days: int = 0) -> FieldValue:
    return FieldValue(value=value, source=source, confidence=conf,
                      retrieved_at=utcnow() - timedelta(days=days))


# --- dedupe ------------------------------------------------------------------------------------
def test_person_matching() -> None:
    assert person_key("Dr. María-José  O'Neil Jr.") == "maria jose oneil"
    assert same_person("Jonathan Smith", "Jonathon Smith")  # one letter off, ratio >= 90
    assert same_person("Smith, Jane", "Jane Smith")  # token order doesn't matter
    assert same_person("Jane A. Smith", "Jane Smith")  # middle initials are ignored
    assert not same_person("Jane Smith", "John Smith")
    assert not same_person("", "")


def test_merge_keeps_most_confident_and_history() -> None:
    a = RawContact(full_name="Jane Smith", domain="acme.io",
                   work_email=field("jane@acme.io", 0.6, "pdl"))
    b = RawContact(full_name="Jane Smith", domain="acme.io",
                   work_email=field("j.smith@acme.io", 0.95, "hunter"),
                   linkedin_url=field("https://www.linkedin.com/in/jane", 0.9, "apollo"))
    merge_fields(a, b)
    assert a.work_email and a.work_email.value == "j.smith@acme.io"
    assert [h.value for h in a.field_history["work_email"]] == ["jane@acme.io"]
    assert a.linkedin_url and "linkedin_url" not in a.field_history
    merge_fields(a, b)  # merging the same data again changes nothing
    assert len(a.field_history["work_email"]) == 1


def test_personal_emails_never_kept() -> None:
    for email in ("jane.smith@gmail.com", "jane@acme-old.com", "jane@notacme.io"):
        raw = RawContact(full_name="Jane", domain="acme.io", work_email=field(email, 0.99))
        assert raw.work_email is None, email
    assert RawContact(full_name="J", domain="acme.io",
                      work_email=field("j@eu.acme.io", 0.9)).work_email


# --- verification ------------------------------------------------------------------------------
def test_email_syntax() -> None:
    assert syntax_ok("jane.o'neil+sdr@acme.co.uk")
    for bad in ("jane@", "@acme.io", "jane..smith@acme.io", ".jane@acme.io", "jane@acme",
                "jane smith@acme.io", "jane@-acme.io"):
        assert not syntax_ok(bad), bad


@pytest.mark.parametrize(("mx", "provider", "verifier", "expected"), [
    (False, "valid", None, ("invalid", "mx_check")),  # no mail server beats any provider claim
    (True, "valid", None, ("valid", "provider_verified")),
    (True, "invalid", None, ("invalid", "provider_verified")),
    (True, None, "valid", ("valid", "provider_verified")),  # verifier asked only when needed
    (True, None, None, ("risky", "mx_check")),
    (None, None, None, ("risky", "unverified")),
])
async def test_verify_email(monkeypatch: pytest.MonkeyPatch, mx: bool | None,
                            provider: VerifyStatus | None, verifier: VerifyStatus | None,
                            expected: tuple[str, str]) -> None:
    async def fake_mx(domain: str) -> bool | None:
        return mx

    class Verifier:
        async def verify_email(self, email: str) -> VerifyStatus | None:
            return verifier

    monkeypatch.setattr(email_verify, "accepts_mail", fake_mx)
    f = field("jane@acme.io", 0.9).model_copy(update={"status": provider})
    out = await verify_email(f, Verifier())
    assert (out.status, out.verification_method) == expected
    assert out.verified == (expected[0] == "valid")


async def test_reserved_domains_skip_dns() -> None:
    assert await email_verify.accepts_mail("lumorapay.example") is None


@pytest.mark.parametrize(("raw", "country", "e164", "status"), [
    ("(212) 555-0123", "US", "+12125550123", "valid"),
    ("+44 20 7946 0123", "GB", "+442079460123", "valid"),
    ("+44 20 7946 0123", "US", "+442079460123", "risky"),  # number's country isn't the contact's
    ("+44 7700 900123", "GB", "+447700900123", "risky"),  # Ofcom drama range: unassigned
    ("call me maybe", "US", "call me maybe", "invalid"),
])
def test_normalize_phone(raw: str, country: str, e164: str, status: str) -> None:
    out = normalize_phone(field(raw, 0.8).model_copy(update={"label": "direct_dial"}), country)
    assert (out.value, out.status, out.label) == (e164, status, "direct_dial")


# --- adapters ----------------------------------------------------------------------------------
@respx.mock
async def test_apollo_search_then_match(http: Http) -> None:
    search = respx.post(url__startswith="https://api.apollo.io/api/v1/mixed_people/api_search"
                        ).mock(return_value=httpx.Response(200, json={"people": [
                            {"id": "p1", "first_name": "Jane", "last_name_obfuscated": "Sm***h",
                             "title": "VP People", "has_email": True}]}))
    match = respx.post(url__startswith="https://api.apollo.io/api/v1/people/match").mock(
        return_value=httpx.Response(200, json={"person": {
            "id": "p1", "first_name": "Jane", "last_name": "Smith", "name": "Jane Smith",
            "title": "VP People", "email": "jane@acme.io", "email_status": "verified",
            "linkedin_url": "http://www.linkedin.com/in/janesmith", "country": "United Kingdom",
            "match_confidence": "high"}}))
    apollo = Apollo("secret-apollo-key", http)
    [jane] = await apollo.search_people("acme.io", ["VP People"], ["VP"], 5)
    sent = search.calls[0].request
    assert sent.headers["x-api-key"] == "secret-apollo-key"
    assert ("q_organization_domains_list[]", "acme.io") in sent.url.params.multi_items()
    assert ("person_seniorities[]", "vp") in sent.url.params.multi_items()
    assert match.calls[0].request.url.params["reveal_personal_emails"] == "false"
    assert jane.work_email and (jane.work_email.status, jane.location_country) == ("valid", "GB")
    assert jane.linkedin_url and jane.refs == {"apollo": "p1"} and apollo.spent == 0.05
    assert not any("secret-apollo-key" in a.detail for a in db.list_audit())


@respx.mock
async def test_hunter_domain_search_and_quota(http: Http) -> None:
    respx.get(url__startswith="https://api.hunter.io/v2/domain-search").mock(
        return_value=httpx.Response(200, json={"data": {"emails": [
            {"value": "jane@acme.io", "type": "personal", "confidence": 94,
             "first_name": "Jane", "last_name": "Smith", "position": "Head of People",
             "linkedin": "https://www.linkedin.com/in/jane", "phone_number": None,
             "verification": {"status": "valid"},
             "sources": [{"uri": "https://acme.io/team"}]},
            {"value": "jobs@acme.io", "type": "generic", "confidence": 90,
             "first_name": None, "last_name": None},
            {"value": "tom@acme.io", "first_name": "Tom", "last_name": "Lee",
             "position": "CFO", "confidence": 70, "verification": {"status": "accept_all"}},
        ]}}))
    respx.get(url__startswith="https://api.hunter.io/v2/email-verifier").mock(
        return_value=httpx.Response(429, json={"errors": [{"code": 429}]}))
    hunter = Hunter("hk", http)
    people = await hunter.search_people("acme.io", ["Head of People", "CFO"], ["Director"], 5)
    assert [(p.full_name, p.work_email.status if p.work_email else None) for p in people] == [
        ("Jane Smith", "valid"), ("Tom Lee", "risky")]
    assert people[0].work_email and str(people[0].work_email.source_url) == "https://acme.io/team"
    with pytest.raises(ProviderError, match="Hunter quota"):
        await hunter.verify_email("jane@acme.io")


@respx.mock
async def test_pdl_free_tier_booleans_and_personal_emails(http: Http) -> None:
    route = respx.get(url__startswith="https://api.peopledatalabs.com/v5/person/search").mock(
        return_value=httpx.Response(200, json={"status": 200, "total": 1, "data": [{
            "full_name": "Jane Smith", "job_title": "Chief People Officer",
            "location_country": "united states", "linkedin_url": "linkedin.com/in/janesmith",
            "work_email": True, "mobile_phone": True, "phone_numbers": [True],
            "personal_emails": ["jane.smith@gmail.com"],
            "recommended_personal_email": "jane.smith@gmail.com"}]}))
    pdl = Pdl("pk", http)
    [jane] = await pdl.search_people("acme.io", ["Chief People Officer"], ["C-level"], 3)
    query = json.loads(route.calls[0].request.url.params["query"])
    assert {"term": {"job_company_website": "acme.io"}} in query["bool"]["must"]
    assert jane.work_email is None and jane.business_phone is None  # booleans, not values
    assert jane.linkedin_url and jane.linkedin_url.value == "https://linkedin.com/in/janesmith"
    assert jane.location_country == "US" and pdl.spent == pytest.approx(0.28)
    respx.get(url__startswith="https://api.peopledatalabs.com/v5/person/enrich").mock(
        return_value=httpx.Response(402, json={"error": {"type": "payment_required"}}))
    with pytest.raises(ProviderError, match="out of credits"):
        await pdl.enrich_person(jane)


async def test_mock_refuses_real_domains() -> None:
    with pytest.raises(ProviderError, match="fictional"):
        await MockProvider("apollo", 0).search_people("deel.com", ["CFO"], ["C-level"], 3)


# --- waterfall ---------------------------------------------------------------------------------
class Fake:
    """A provider that knows a fixed set of people and fields."""

    def __init__(self, name: str, people: list[RawContact], *, fail: bool = False,
                 search: bool = True) -> None:
        self.name = self.label = name
        self.spent = 0.0
        self.people, self.fail, self.search = people, fail, search
        self.enriched: list[str] = []

    def cost_per_call(self) -> float:
        return 0.1

    async def search_people(self, domain: str, titles: list[str], seniorities: list[Seniority],
                            limit: int) -> list[RawContact]:
        if self.fail:
            raise ProviderError(f"{self.name} quota or rate limit reached")
        self.spent += 0.1
        return [p.model_copy(update={"seen_by": [self.name]}) for p in self.people] \
            if self.search else []

    async def enrich_person(self, raw: RawContact) -> RawContact:
        self.enriched.append(raw.full_name)
        self.spent += 0.1
        hit = next((p for p in self.people if same_person(p.full_name, raw.full_name)), None)
        return hit or RawContact(full_name=raw.full_name, domain=raw.domain)


def person(name: str, title: str, **fields: FieldValue) -> RawContact:
    return RawContact(full_name=name, title=title, domain="acme.io", **fields)


CFG = ProvidersConfig(order=["apollo", "pdl", "hunter"], max_contacts=2,
                      thresholds={"work_email": 0.8, "business_phone": 0.7, "linkedin_url": 0.8})


async def test_waterfall_stops_when_fields_are_confident(tmp_db: Path) -> None:
    full = {"work_email": fv("cpo@acme.io", "a", 0.9), "business_phone": fv("+12125550100",
            "a", 0.8), "linkedin_url": fv("https://www.linkedin.com/in/cpo", "a", 0.9)}
    first = Fake("a", [person("Ada Chief", "Chief People Officer", **full),
                       person("Bo Engineer", "Software Engineer"),  # not a buyer persona
                       person("Cy Recruiter", "Recruiting Manager",
                              work_email=fv("cy@acme.io", "a", 0.5))])
    second = Fake("b", [person("Cy Recruiter", "Recruiting Manager",
                               work_email=fv("cy@acme.io", "b", 0.95, status="valid"))],
                  search=False)
    broken = Fake("c", [], fail=True)
    result = await run_waterfall("acme.io", 300, [broken, first, second], CFG, active_config())
    assert [p.full_name for p in result.people] == ["Ada Chief", "Cy Recruiter"]
    assert second.enriched == ["Cy Recruiter"]  # Ada already had every field: not re-bought
    cy = result.people[1]
    assert cy.work_email and cy.work_email.confidence == 0.95
    assert "work_email" not in cy.field_history  # same address, so nothing to keep
    assert result.cost_usd == pytest.approx(0.3)
    assert result.errors == ["c quota or rate limit reached: skipped it for 2 remaining "
                             "contact(s) at this account."]


async def test_known_contacts_are_not_rebought(tmp_db: Path) -> None:
    known = person("Ada Chief", "CFO", work_email=fv("ada@acme.io", "hunter", 0.9),
                   business_phone=fv("+12125550100", "pdl", 0.9),
                   linkedin_url=fv("https://www.linkedin.com/in/ada", "pdl", 0.9))
    provider = Fake("a", [], search=False)
    result = await run_waterfall("acme.io", 300, [provider], CFG, active_config(), [known])
    assert provider.enriched == [] and [p.full_name for p in result.people] == ["Ada Chief"]


def test_waterfall_config_defaults(tmp_db: Path) -> None:
    cfg = active_providers_config()
    assert cfg.order == ["apollo", "pdl", "hunter"] and cfg.thresholds["work_email"] == 0.8
