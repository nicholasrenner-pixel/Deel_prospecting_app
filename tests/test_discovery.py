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
<h3>Tom Brandt</h3><p>VP People</p><p>Our Story</p><p>We started in 2019.</p>"""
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
    assert set(known.job.stages.values()) == {"done (demo replay)"}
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
