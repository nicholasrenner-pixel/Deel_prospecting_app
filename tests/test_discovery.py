"""End-to-end discovery against a fully mocked company site and Greenhouse board (no network)."""

import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import respx
from streamlit.testing.v1 import AppTest

from deel_signal.collectors.base import Findings
from deel_signal.collectors.website import WebsiteCollector
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.http import Http
from deel_signal.core.models import Signal, utcnow
from deel_signal.enrichment.pipeline import discover, merge_signals

SITE = "https://acmewidgets.io"
APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")
RECENT = (utcnow() - timedelta(days=30)).date().isoformat()
OLDER = (utcnow() - timedelta(days=60)).date().isoformat()


def html(body: str, head: str = "") -> httpx.Response:
    return httpx.Response(200, text=f"<html><head>{head}</head><body>{body}</body></html>",
                          headers={"content-type": "text/html; charset=utf-8"})


HOME_HEAD = """<title>Acme Widgets | Payroll widgets</title>
<link rel="alternate" type="application/rss+xml" href="/feed.xml">
<script type="application/ld+json">{"@context": "https://schema.org", "@type": "Organization",
 "name": "Acme Widgets", "logo": {"@type": "ImageObject", "url": "/img/logo.png"},
 "numberOfEmployees": {"@type": "QuantitativeValue", "value": 320},
 "address": {"@type": "PostalAddress", "addressCountry": "GB", "addressLocality": "London"},
 "sameAs": ["https://www.linkedin.com/company/acme-widgets"]}</script>"""
HOME = """<nav><a href="/about">About</a><a href="/careers">Careers</a><a href="/team">Team</a>
<a href="/locations">Locations</a><a href="/press">Press</a><a href="/private/admin">Admin</a>
<a href="/blog/2026/some-post">Blog</a><a href="/products/widgets">Product</a>
<a href="https://www.linkedin.com/company/acme-widgets">LinkedIn</a></nav>
<p>We are a remote-first team building payroll widgets.</p>"""
CAREERS = """<h1>Join us</h1><a href="https://job-boards.greenhouse.io/acmewidgets">Open roles</a>
<script src="https://boards.greenhouse.io/embed/job_board/js?for=acmewidgets"></script>"""
ABOUT = """<h2>Leadership</h2><h3>Jane Okafor</h3><p>Chief Executive Officer</p>
<h3>Tom Brandt</h3><p>VP People</p><h3>Rosa Lindqvist</h3><p>Former CEO of Examplecorp</p>
<p>Our Story</p><p>We started in 2019.</p>
<h2>Backed by great investors</h2><h3>Milo Hartwell</h3><p>Founder &amp; CEO of Samplesoft</p>
<h3>Ines Varga</h3><p>Chief Executive Officer</p>"""  # fictional; not staff, so never saved
LOCATIONS = """<h2>London, UK</h2><h2>Lisbon, Portugal</h2>
<address>10 Hauptstrasse, Berlin, Germany</address>"""
PRESS = f"""<ul><li><time datetime="{RECENT}">x</time>
<a href="/press/series-b">Acme Widgets raises $40M Series B to grow worldwide</a></li>
<li><time datetime="{OLDER}">y</time><h3>Acme Widgets appoints a new Chief People Officer</h3></li>
</ul>"""
FEED = """<rss><channel><item><title>Acme Widgets opens office in Singapore</title>
<link>https://acmewidgets.io/press/singapore</link><pubDate>{date}</pubDate></item></channel></rss>"""


def gh_job(i: int, title: str, location: str, content: str = "Join Acme Widgets.") -> dict:
    return {"id": i, "title": title, "location": {"name": location}, "offices": [],
            "absolute_url": f"https://job-boards.greenhouse.io/acmewidgets/jobs/{i}",
            "first_published": utcnow().isoformat(), "content": content}


BOARD = {"jobs": [
    gh_job(1, "Senior Engineer", "Remote - Poland"),
    gh_job(2, "Account Executive", "São Paulo, Brazil"),
    gh_job(3, "Head of People", "London, UK"),
    gh_job(4, "Freelance Designer", "Lisbon"),
    gh_job(5, "Support Specialist (Contractor)", "Manila, Philippines",
           "Acme Widgets pays contractors through Rippling and Remote.com today."),
    gh_job(6, "Data Analyst", "Berlin"),
]}


@pytest.fixture
def site() -> respx.Router:
    from email.utils import format_datetime
    router = respx.mock(assert_all_called=False)
    router.get(f"{SITE}/robots.txt").mock(return_value=httpx.Response(
        200, text="User-agent: *\nDisallow: /private\n"))
    router.get(f"{SITE}/").mock(return_value=html(HOME, HOME_HEAD))
    router.get(f"{SITE}/careers").mock(return_value=html(CAREERS))
    router.get(f"{SITE}/about").mock(return_value=html(ABOUT))
    router.get(f"{SITE}/locations").mock(return_value=html(LOCATIONS))
    router.get(f"{SITE}/press").mock(return_value=html(PRESS))
    router.get(f"{SITE}/feed.xml").mock(return_value=httpx.Response(
        200, text=FEED.format(date=format_datetime(utcnow() - timedelta(days=10)))))
    router.get("https://boards-api.greenhouse.io/v1/boards/acmewidgets/jobs").mock(
        return_value=httpx.Response(200, text=json.dumps(BOARD)))
    router.get(url__regex=rf"{SITE}/.*").mock(return_value=httpx.Response(404))  # everything else
    return router


async def test_website_collector(site: respx.Router, http: Http) -> None:
    with site:
        f = Findings(domain="acmewidgets.io", website=f"{SITE}/")
        await WebsiteCollector(max_pages=15).collect(f, http)
    fetched = {str(c.request.url) for c in site.calls}
    assert f"{SITE}/private/admin" not in fetched  # robots.txt respected
    assert f"{SITE}/products/widgets" not in fetched  # not a page type we crawl
    assert f"{SITE}/blog/2026/some-post" not in fetched
    assert not any("linkedin.com" in u for u in fetched)  # recorded, never fetched
    assert f.name == "Acme Widgets" and f.employee_count == 320 and f.hq_country == "GB"
    assert f.logo_url == f"{SITE}/img/logo.png"
    assert sorted(f.office_countries) == ["DE", "GB", "PT"]
    assert f.linkedin_company_url
    assert "linkedin.com/company/acme-widgets" in f.linkedin_company_url.value
    assert [(p.name, p.title) for p in f.people] == [("Jane Okafor", "Chief Executive Officer"),
                                                    ("Tom Brandt", "VP People")]
    assert [s.type for s in f.signals] == ["remote_policy"]
    assert f.feed_urls == [f"{SITE}/feed.xml"]
    assert [a.title for a in f.press_items] == [
        "Acme Widgets raises $40M Series B to grow worldwide",
        "Acme Widgets appoints a new Chief People Officer"]
    assert any("boards.greenhouse.io/embed" in u for u in f.outbound_urls)


async def test_full_discovery_then_idempotent_rerun(site: respx.Router, http: Http,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "sdr@example.org")
    get_settings.cache_clear()
    updates: list[tuple[str, str, str]] = []
    with site:
        [first] = await discover(["acmewidgets.io"], lambda *a: updates.append(a), http=http)
        [second] = await discover(["acmewidgets.io"], http=http)

    c = first.company
    assert c is not None and first.job.status == "done", first.job.errors
    assert c.open_roles_by_country == {"PL": 1, "BR": 1, "GB": 1, "PT": 1, "PH": 1, "DE": 1}
    by_type = {s.type: s for s in c.signals}
    gap = next(s for s in c.signals
               if s.type == "new_country" and "no local office" in s.description)
    assert gap.countries == ["PL", "BR", "PH"]  # hiring there, no office on the site
    assert by_type["funding"].description == "Raised a $40M Series B"
    assert c.funding_stage == "Series B"
    assert by_type["competitor_detected"].description == "Remote referenced in job posts"
    assert c.competitor_in_use == "Remote" and "Rippling" in c.detected_hr_stack
    assert {"intl_hiring", "contractor_heavy", "hr_leader_hired", "remote_policy"} <= set(by_type)
    assert any(s.countries == ["SG"] for s in c.signals if s.type == "new_country")  # feed news
    assert c.total_score >= 80, c.score_explanation
    assert ("acmewidgets.io", "ats_jobs", "done") in updates

    assert second.company is not None and second.company.id == c.id
    assert len(second.company.signals) == len(c.signals)  # merged, not duplicated
    assert len(db.list_companies()) == 1 and len(db.list_snapshots("acmewidgets.io")) == 2
    fetch_log = [a for a in db.list_audit() if a.action == "fetch"]
    assert fetch_log and all(a.request_id == str(first.job.id) for a in fetch_log)


async def test_crawler_needs_contact_email(tmp_db: Path) -> None:
    with pytest.raises(ValueError, match="CRAWLER_CONTACT_EMAIL"):
        await discover(["acmewidgets.io"])


async def test_demo_domains_replay_offline(seeded_db: Path) -> None:
    with respx.mock:  # any real request would fail the test
        [known, unknown] = await discover(["lumorapay.example", "nobody.example"])
    assert known.company and known.company.name == "Lumora Pay" and known.job.status == "done"
    stages = known.job.stages
    assert {stages[s] for s in ("website", "ats_jobs", "news", "techstack")} == {
        "done (demo replay)"}
    assert stages["providers"].startswith("done: ") and stages["verify"].startswith("done: ")
    assert known.job.cost_usd > 0 and db.list_contacts(known.company.id)
    assert unknown.company is None and unknown.job.status == "failed"


def test_merge_signals_keeps_events_and_first_seen() -> None:
    now = utcnow()

    def sig(type_: str, desc: str, days: int) -> Signal:
        return Signal(type=type_, description=desc, evidence_url="https://a.io/",
                      detected_at=now - timedelta(days=days))

    old = [sig("funding", "Raised $5M", 90), sig("intl_hiring", "3 roles", 20),
           sig("remote_policy", "remote-first", 40)]
    new = [sig("remote_policy", "remote-first", 0), sig("intl_hiring", "5 roles", 0)]
    merged = merge_signals(old, new, clean=True)
    assert {s.description for s in merged} == {"Raised $5M", "5 roles", "remote-first"}
    remote = next(s for s in merged if s.type == "remote_policy")
    assert remote.id == old[2].id and remote.detected_at == old[2].detected_at
    assert len(merge_signals(old, new, clean=False)) == 4  # a failed stage keeps old state


def test_discovery_page_runs_demo_domain(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.switch_page("app_pages/discovery.py").run()
    at.text_area[0].set_value("lumorapay.example\nnot a domain")
    at.button[0].click().run()
    assert not at.exception
    assert "not a domain" in at.warning[1].value  # [0] is the demo banner
    results = at.dataframe[1].value  # [0] progress board, [1] results, [2] recent jobs
    assert list(results["Account"]) == ["Lumora Pay"]


HUNTER = {"data": {"emails": [
    {"value": "tom.brandt@acmewidgets.io", "type": "personal", "confidence": 92,
     "first_name": "Tom", "last_name": "Brandt", "position": "VP People",
     "verification": {"status": "valid"}, "phone_number": "+44 20 7946 0555",
     "sources": [{"uri": "https://acmewidgets.io/about"}]},
    {"value": "t.brandt@gmail.com", "type": "personal", "confidence": 99,  # personal: dropped
     "first_name": "Tim", "last_name": "Other", "position": "CFO",
     "verification": {"status": "webmail"}},
]}}


async def test_real_domain_contacts_through_hunter(site: respx.Router, http: Http,
                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    from deel_signal.enrichment import email_verify

    async def has_mx(domain: str) -> bool:
        return True

    monkeypatch.setattr(email_verify, "accepts_mail", has_mx)
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "sdr@example.org")
    monkeypatch.setenv("HUNTER_API_KEY", "hunter-secret")
    get_settings.cache_clear()
    site.get(url__startswith="https://api.hunter.io/v2/domain-search").mock(
        return_value=httpx.Response(200, json=HUNTER))
    site.get(url__startswith="https://api.hunter.io/v2/email-finder").mock(
        return_value=httpx.Response(200, json={"data": {"email": None}}))
    with site:
        [r] = await discover(["acmewidgets.io"], http=http)
        [again] = await discover(["acmewidgets.io"], http=http)

    assert r.job.stages["providers"].startswith("done: ") and r.job.cost_usd > 0
    people = {p.full_name: p for p in db.list_contacts(r.company.id if r.company else None)}
    # Jane Okafor (CEO) is on the team page and no provider had her; Tim's only address was a
    # personal gmail. Both are kept as people with no email: "Not available from licensed sources".
    assert set(people) == {"Tom Brandt", "Jane Okafor", "Tim Other"}
    assert people["Tim Other"].work_email is None and people["Jane Okafor"].work_email is None
    tom = people["Tom Brandt"]
    assert tom.work_email and (tom.work_email.value, tom.work_email.status) == (
        "tom.brandt@acmewidgets.io", "valid")
    assert tom.business_phone and tom.business_phone.value == "+442079460555"
    assert tom.persona == "CHRO/VP People" and tom.region_rule == "UK_GDPR"
    assert len(db.list_contacts(again.company.id if again.company else None)) == 3  # no dupes
    assert not any("hunter-secret" in a.detail for a in db.list_audit())


async def test_real_domain_without_keys_saves_team_page_names_only(site: respx.Router, http: Http,
                                                              monkeypatch: pytest.MonkeyPatch,
                                                              ) -> None:
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "sdr@example.org")
    get_settings.cache_clear()
    with site:
        [r] = await discover(["acmewidgets.io"], http=http)
    assert r.job.stages["providers"] == (
        "skipped: no licensed provider configured (2 named on the company's site)")
    assert any("not available from licensed sources" in n for n in r.notes)
    assert r.company
    people = {c.full_name: c for c in db.list_contacts(r.company.id)}
    assert set(people) == {"Jane Okafor", "Tom Brandt"}  # from /about, name and title only
    tom = people["Tom Brandt"]
    assert tom.title == "VP People" and tom.persona == "CHRO/VP People"
    assert tom.work_email is None and tom.business_phone is None and tom.linkedin_url is None
    assert tom.listed_on and tom.listed_on.source == "company_website"
    assert str(tom.listed_on.source_url) == f"{SITE}/about"
    assert tom.region_rule == "UK_GDPR" and "company website" in (tom.lawful_basis or "")


async def test_demo_rerun_merges_contacts(seeded_db: Path) -> None:
    company = db.get_company_by_domain("lumorapay.example")
    assert company
    before = {c.id for c in db.list_contacts(company.id)}
    await discover(["lumorapay.example"])
    await discover(["lumorapay.example"])
    after = db.list_contacts(company.id)
    assert {c.id for c in after} == before  # the mocks found the same people: merged, not added
    assert all(c.contact_score > 0 for c in after)


def test_contacts_page_filters_by_account(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/contacts.py")
    at.query_params["company"] = "lumorapay.example"
    at.run()
    assert not at.exception
    table = at.dataframe[0].value
    assert set(table["Account"]) == {"Lumora Pay"} and len(table) >= 3
    assert table["Email check"].str.contains("Not available from licensed sources|🟢|🟡|🔴").all()


def test_providers_page_save_order(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/providers.py").run()
    assert not at.exception
    keys = at.dataframe[0].value
    assert list(keys["Status"]) == ["⚪ Off: no API key"] * 3 + ["⚪ Off: template drafts"]
    at.multiselect(key="p_order").set_value(["hunter", "apollo"]).run()
    next(b for b in at.button if b.label == "Save waterfall").click().run()
    from deel_signal.providers.registry import active_providers_config
    assert active_providers_config().order == ["hunter", "apollo"]


def test_icp_search_runs_discovery_in_demo_mode(seeded_db: Path) -> None:
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/discovery.py").run()
    at.multiselect[0].set_value(["US"])  # HQ country
    next(b for b in at.button if b.label == "Find companies and signals").click().run()
    assert not at.exception
    results = next(d.value for d in at.dataframe if "Contacts" in d.value.columns)
    hq_us = {c.name for c in db.list_companies() if c.hq_country == "US"
             and c.employee_count and 50 <= c.employee_count <= 2000}
    assert set(results["Account"]) <= hq_us and len(results) > 0
    industry = next(m for m in at.multiselect if m.label == "Industry")
    assert len(industry.options) >= 55 and {"SaaS", "Logistics & supply chain"} <= set(
        industry.options)


async def test_company_outside_the_market_is_skipped_before_contacts(
        site: respx.Router, http: Http, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "sdr@example.org")
    monkeypatch.setenv("ONLY_HQ_COUNTRY", "US")
    get_settings.cache_clear()
    with site:
        [r] = await discover(["acmewidgets.io"], http=http)  # HQ London on its own site
    assert r.company is None and r.job.status == "done"
    assert r.job.stages["providers"] == "skipped"
    assert r.job.stages["score"] == "skipped: HQ outside United States"
    assert any("headquartered in United Kingdom" in n for n in r.notes)
    assert db.list_companies() == [] and db.list_contacts() == []


async def test_hq_hint_from_a_company_search_keeps_a_us_company(
        site: respx.Router, http: Http, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "sdr@example.org")
    monkeypatch.setenv("ONLY_HQ_COUNTRY", "US")
    get_settings.cache_clear()
    with site:
        [r] = await discover(["acmewidgets.io"], http=http,
                             hq_hints={"acmewidgets.io": "US-CA"})
    assert r.company is not None and r.company.hq_country == "US"
    assert r.company.hq_state == "CA"
    gap = next(s for s in r.company.signals if s.type == "new_country" and s.countries)
    assert "US" not in gap.countries  # hiring abroad from a US HQ is the EOR signal


def test_pages_show_only_market_companies(seeded_db: Path,
                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ONLY_HQ_COUNTRY", "US")
    get_settings.cache_clear()
    market = db.list_companies(market_only=True)
    assert market and {c.hq_country for c in market} == {"US"}
    assert len(db.list_companies()) == 25  # compliance and retention still see everyone
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert at.metric[0].value == str(len(market))  # "Accounts found"
    at.switch_page("app_pages/contacts.py").run()
    assert not at.exception
    shown = set(at.dataframe[0].value["Account"])
    assert shown and shown <= {c.name for c in market}


def test_us_state_from_the_sites_own_address() -> None:
    from deel_signal.collectors.website import _address_state
    org = {"address": {"@type": "PostalAddress", "addressCountry": "US",
                       "addressLocality": "Austin", "addressRegion": "Texas"}}
    assert _address_state(org) == "TX"
    assert _address_state({"address": "500 Main St, Boise, ID 83702"}) == "ID"
    assert _address_state({"address": {"addressCountry": "GB"}}) is None
