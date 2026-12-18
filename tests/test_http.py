import httpx
import pytest
import respx
import structlog

from deel_signal.core import db
from deel_signal.core.http import ForbiddenHostError, Http
from deel_signal.providers.apollo import BASE, Apollo
from deel_signal.providers.base import RawContact


@respx.mock
async def test_never_fetches_linkedin(http: Http) -> None:
    li = respx.get(url__regex=r".*linkedin\.com.*").mock(return_value=httpx.Response(200))
    with pytest.raises(ForbiddenHostError):
        await http.get("https://www.linkedin.com/company/acme", source="test")
    with pytest.raises(ForbiddenHostError):
        await http.get("https://uk.linkedin.com/in/someone", source="test")
    assert not li.called


@respx.mock
async def test_refuses_redirects_to_linkedin(http: Http) -> None:
    li = respx.get(url__regex=r".*linkedin\.com.*").mock(return_value=httpx.Response(200))
    respx.get("https://acmewidgets.io/linkedin").mock(return_value=httpx.Response(
        302, headers={"Location": "https://www.linkedin.com/company/acme"}))
    with pytest.raises(ForbiddenHostError):
        await http.get("https://acmewidgets.io/linkedin", source="test")
    assert not li.called


@respx.mock
async def test_retries_5xx_then_succeeds(http: Http) -> None:
    route = respx.get("https://api.example.org/x").mock(
        side_effect=[httpx.Response(503), httpx.Response(429), httpx.Response(200, text="ok")])
    r = await http.get("https://api.example.org/x", source="test")
    assert (r.status, r.text, route.call_count) == (200, "ok", 3)


@respx.mock
async def test_gives_up_after_attempts_and_returns_status(http: Http) -> None:
    route = respx.get("https://api.example.org/down").mock(return_value=httpx.Response(503))
    r = await http.get("https://api.example.org/down", source="test")
    assert r.status == 503 and route.call_count == 3


@respx.mock
async def test_cache_and_audit(http: Http) -> None:
    from datetime import timedelta
    route = respx.get("https://acmewidgets.io/").mock(
        return_value=httpx.Response(200, text="<html></html>",
                                    headers={"content-type": "text/html"}))
    with structlog.contextvars.bound_contextvars(request_id="job-1"):
        first = await http.get("https://acmewidgets.io/", source="company_website",
                               ttl=timedelta(hours=1))
        second = await http.get("https://acmewidgets.io/", source="company_website",
                                ttl=timedelta(hours=1))
    assert route.call_count == 1 and not first.cached and second.cached and second.is_html
    fetches = [a for a in db.list_audit() if a.action == "fetch"]
    assert len(fetches) == 1  # cache hits fetch nothing from the source, so they aren't audited
    assert fetches[0].request_id == "job-1" and "200 https://acmewidgets.io/" in fetches[0].detail


@respx.mock
async def test_caps_body_size(tmp_db: object) -> None:
    respx.get("https://big.example.org/").mock(return_value=httpx.Response(200, text="x" * 500_000))
    client = Http("t", 0, max_bytes=10_000)
    try:
        r = await client.get("https://big.example.org/", source="test")
    finally:
        await client.aclose()
    assert len(r.text) == 10_000


async def test_audit_never_holds_query_strings(http: Http) -> None:
    """Provider queries carry names and emails; the audit log keeps only host and path."""
    with respx.mock:
        respx.get("https://api.example/people").mock(return_value=httpx.Response(200, json={}))
        await http.get("https://api.example/people", source="test",
                       params={"email": "jane.doe@acme.example", "name": "Jane Doe"})
    [entry] = [a for a in db.list_audit() if a.action == "fetch"]
    assert entry.detail == "200 https://api.example/people"


async def test_apollo_check_key(http: Http) -> None:
    with respx.mock:
        route = respx.get(f"{BASE}/auth/health")
        route.mock(return_value=httpx.Response(200, json={"is_logged_in": True}))
        assert await Apollo("k", http).check_key() == (True, "")
        route.mock(return_value=httpx.Response(401, json={}))
        ok, why = await Apollo("k", http).check_key()
        assert not ok and "401" in why


async def test_hunter_opt_out_goes_on_the_suppression_list(http: Http) -> None:
    from deel_signal.core.compliance import Suppression
    from deel_signal.providers.hunter import BASE as HUNTER
    from deel_signal.providers.hunter import Hunter

    with respx.mock:
        respx.get(f"{HUNTER}/email-finder").mock(return_value=httpx.Response(451, json={}))
        respx.get(f"{HUNTER}/email-verifier").mock(return_value=httpx.Response(451, json={}))
        hunter = Hunter("k", http)
        raw = await hunter.enrich_person(RawContact(full_name="Jo Opt", domain="acme.example"))
        assert raw.work_email is None
        assert await hunter.verify_email("jo.opt@acme.example") is None
    sup = Suppression.load()
    assert sup.reason("Jo Opt", "acme.example") and sup.reason("X", "acme.example",
                                                             "jo.opt@acme.example")


def test_retry_after_header_is_honored_and_capped() -> None:
    from deel_signal.core.http import retry_after

    assert retry_after("2") == 2 and retry_after("600") == 30 and retry_after("-1") == 0
    assert retry_after(None) is None and retry_after("Wed, 21 Oct 2026 07:28:00 GMT") is None


async def test_429_with_retry_after_is_retried(http: Http) -> None:
    with respx.mock:
        route = respx.get("https://api.example/x")
        route.side_effect = [httpx.Response(429, headers={"Retry-After": "1"}),
                             httpx.Response(200, text="ok")]
        r = await http.get("https://api.example/x", source="test")
    assert r.status == 200 and route.call_count == 2
