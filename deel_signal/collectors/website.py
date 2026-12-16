"""Company website crawler: robots.txt first, then a polite breadth-first crawl of a few page types.

Pulls out: company name, HQ and office countries (schema.org addresses, <address>, location pages),
remote-first language, the company's LinkedIn page link (recorded, never fetched), leaders the
company publishes on its own team pages, dated press headlines, RSS/Atom feeds, and every
outbound link/iframe/script for the ATS and tech-stack collectors. No logins, cookies or CAPTCHAs.
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from deel_signal.collectors.base import Article, CollectorError, Findings, Person
from deel_signal.collectors.locations import parse_location, us_state
from deel_signal.core.config import CRAWLER_TOKEN
from deel_signal.core.dedupe import canonical_domain
from deel_signal.core.http import ForbiddenHostError, Http, is_blocked
from deel_signal.core.models import FieldValue, utcnow

DAY = timedelta(days=1)
PATH_KEYWORDS = ("about", "team", "leadership", "people", "careers", "jobs", "join",
                 "locations", "offices", "contact", "press", "news", "company")
OFFICE_PATHS = ("locations", "offices", "contact")
TEAM_PATHS = ("team", "leadership", "about", "people", "company")
PRESS_PATHS = ("press", "news")
ORG_TYPES = {"Organization", "Corporation", "LocalBusiness", "OnlineBusiness", "NGO"}

REMOTE_RE = re.compile(r"\b(remote[- ]first|work from anywhere|fully remote|fully distributed|"
                       r"distributed[- ]first|remote[- ]native)\b", re.IGNORECASE)
TITLE_RE = re.compile(r"\b(CEO|CFO|COO|CTO|CPO|CHRO|CRO|CMO|Chief|Founder|Co-?founder|President|"
                      r"VP|Vice President|Head of|Director|General Counsel)\b")
NAME_WORD = r"[A-ZÀ-Ý][a-zà-ÿ'’.-]+"
NAME_RE = re.compile(rf"{NAME_WORD}(?: (?:de |van |von |da |di )?{NAME_WORD}){{1,3}}")
# People listed under these headings are not the company's staff.
OUTSIDERS_RE = re.compile(r"\b(investors?|backed by|backers|advisors?|advisory|board|angels?|"
                          r"partners|customers|testimonials?)\b", re.IGNORECASE)
STAFF_RE = re.compile(r"\b(team|leadership|leaders|executives?|management|founders)\b",
                      re.IGNORECASE)
# "CEO of Squarespace", "Partner at YC": a job at another company. Function words are fine.
OTHER_ORG_RE = re.compile(r"\b(?:of|at)\s+(?!(?:the\s+)?(?:People|Finance|HR|Human|Talent|"
                          r"Engineering|Operations|Product|Sales|Marketing|Design|Growth|Legal|"
                          r"Revenue|Customer|Business|Global|International|Strategy|Data|"
                          r"Security|Infrastructure|Research|Technology|Staff|Partnerships|"
                          r"Communications|Brand|Accounting|Payroll|Total|Compensation|Benefits|"
                          r"Recruiting|Workplace|IT|Information|Corporate|Board|Directors)\b)"
                          r"([A-Z][\w&.-]*)")
NOT_NAMES = {"Our", "The", "Meet", "Team", "About", "Contact", "Leadership", "Careers", "Join",
             "Board", "Investors", "Read", "More", "Learn", "View", "See"}


async def load_robots(http: Http, domain: str) -> RobotFileParser:
    """RFC 9309: missing robots.txt (404/410) allows all; 5xx or unreachable disallows all.
    We also treat 401/403 as disallow: it signals a bot wall we must not get around."""
    rp = RobotFileParser()
    disallow_all = ["User-agent: *", "Disallow: /"]
    try:
        r = await http.get(f"https://{domain}/robots.txt", source="robots_txt", ttl=DAY)
    except httpx.HTTPError:
        rp.parse(disallow_all)
        return rp
    if r.ok:
        rp.parse(r.text.splitlines())
    elif r.status in (401, 403) or r.status >= 500:
        rp.parse(disallow_all)
    else:
        rp.parse([])  # no rules: everything allowed
    return rp


def _normalize(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc.lower()}{p.path.rstrip('/') or '/'}"


def _same_site(url: str, domain: str) -> bool:
    try:
        return canonical_domain(urlparse(url).netloc) == domain
    except ValueError:
        return False


def _wanted(url: str) -> bool:
    segs = [s for s in urlparse(url).path.lower().split("/") if s]
    if segs and re.fullmatch(r"[a-z]{2}(-[a-z]{2})?", segs[0]):  # /en/careers, /en-gb/about
        segs = segs[1:]
    if not segs:
        return True
    return len(segs) <= 2 and any(k in segs[0] for k in PATH_KEYWORDS)


def _parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _jsonld_orgs(tree: HTMLParser) -> Iterator[dict[str, Any]]:
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if not isinstance(node, dict):
                continue
            stack.extend(node.get("@graph", []))
            types = node.get("@type", [])
            if ORG_TYPES & set(types if isinstance(types, list) else [types]):
                yield node


def _address_countries(org: dict[str, Any]) -> list[str]:
    """schema.org address / location -> countries, HQ address first."""
    out: list[str] = []
    places = [org.get("address")] + [loc.get("address") if isinstance(loc, dict) else None
                                     for loc in _as_list(org.get("location"))]
    for addr in places:
        for a in _as_list(addr):
            if isinstance(a, str):
                out += sorted(parse_location(a))
            elif isinstance(a, dict):
                country = a.get("addressCountry")
                if isinstance(country, dict):
                    country = country.get("name")
                text = country if isinstance(country, str) else a.get("addressLocality", "")
                out += sorted(parse_location(text))
    return list(dict.fromkeys(out))


def _address_state(org: dict[str, Any]) -> str | None:
    """The US state of the first schema.org address: addressRegion, or a 'City, ST' string."""
    for a in _as_list(org.get("address")):
        if isinstance(a, str):
            return us_state(a)
        if isinstance(a, dict):
            region = a.get("addressRegion")
            return us_state(region if isinstance(region, str) else None)
    return None


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else ([] if value is None else [value])


def _employee_count(org: dict[str, Any]) -> int | None:
    n = org.get("numberOfEmployees")
    if isinstance(n, dict):
        n = n.get("value") or n.get("maxValue") or n.get("minValue")
    try:
        return int(n) if n is not None else None
    except (TypeError, ValueError):
        return None


def _site_name(tree: HTMLParser) -> str | None:
    og = tree.css_first('meta[property="og:site_name"]')
    if og and (content := og.attributes.get("content")):
        return str(content).strip()
    title = tree.css_first("title")
    if title and (text := title.text(strip=True)):
        return re.split(r"\s+[|–—:-]\s+", text)[0].strip() or None
    return None


def _own_role(title: str, company: str | None) -> bool:
    """False for 'Former ...' and for a role at another company."""
    if re.search(r"\b(former|ex-)", title, re.IGNORECASE):
        return False
    m = OTHER_ORG_RE.search(title)
    return m is None or bool(company and company.lower().startswith(m.group(1).lower()))


def _is_name(line: str) -> bool:
    return (len(line) <= 40 and NAME_RE.fullmatch(line) is not None
            and not TITLE_RE.search(line) and line.split()[0] not in NOT_NAMES)


def _dated_headline(t: Node) -> tuple[str, str | None] | None:
    """Walk up from a <time> to the nearest element holding a headline (and maybe a link)."""
    node: Node | None = t
    for _ in range(4):
        node = node.parent if node is not None else None
        if node is None:
            return None
        h = node.css_first("h1, h2, h3, h4, a")
        if h is not None and 15 <= len(text := h.text(strip=True)) <= 200:
            link = h if h.tag == "a" else h.css_first("a")
            return text, link.attributes.get("href") if link is not None else None
    return None


class WebsiteCollector:
    name = "website"

    def __init__(self, max_pages: int = 15) -> None:
        self.max_pages = max_pages

    async def collect(self, f: Findings, http: Http) -> None:
        robots = await load_robots(http, f.domain)
        if delay := robots.crawl_delay(CRAWLER_TOKEN):
            http.slow_down(f.domain, float(delay))

        start = f"https://{f.domain}/"
        queue = deque([start, urljoin(start, "careers"), urljoin(start, "about")])
        seen: set[str] = set()
        outbound: dict[str, None] = {}
        tried_www = False
        while queue and len(f.pages) < self.max_pages and len(seen) < 200:
            url = _normalize(queue.popleft())
            if url in seen:
                continue
            seen.add(url)
            if not robots.can_fetch(CRAWLER_TOKEN, url):
                f.notes.append(f"robots.txt asks us not to crawl {urlparse(url).path}")
                continue
            try:
                r = await http.get(url, source="company_website", ttl=DAY)
            except (httpx.HTTPError, ForbiddenHostError):  # e.g. a /linkedin redirect
                if not f.pages and not tried_www:  # some sites only answer on www.
                    tried_www = True
                    queue.appendleft(f"https://www.{f.domain}/")
                continue
            if not r.ok or not r.is_html:
                continue
            first = not f.pages
            f.pages.append(r.url)
            if first:
                f.website = _normalize(r.url)
            tree = HTMLParser(r.text)
            for link in self._links(tree, r.url):
                if _same_site(link, f.domain):
                    if _wanted(link):
                        queue.append(link)
                elif not is_blocked(urlparse(link).netloc):
                    outbound[link] = None
            self._parse(f, r.url, tree, first)

        f.outbound_urls = list(outbound)
        if not f.pages:
            raise CollectorError("Couldn't read any page on the site "
                                 "(robots.txt, a bot wall, or the site is down).")

    @staticmethod
    def _links(tree: HTMLParser, base: str) -> Iterator[str]:
        for node in tree.css("a[href], iframe[src], script[src]"):
            raw = node.attributes.get("href") or node.attributes.get("src") or ""
            url = urljoin(base, raw.strip())
            if url.startswith(("http://", "https://")):
                yield url.split("#")[0]

    def _parse(self, f: Findings, url: str, tree: HTMLParser, homepage: bool) -> None:
        path = urlparse(url).path.lower()
        orgs = list(_jsonld_orgs(tree))
        for org in orgs:
            countries = _address_countries(org)
            if countries and not f.hq_country:
                f.hq_country = countries[0]
            if f.hq_country == "US" and not f.hq_state:
                f.hq_state = _address_state(org)
            for c in countries:
                f.add_office(c)
            f.employee_count = f.employee_count or _employee_count(org)
            logo = org.get("logo")
            logo = logo.get("url") if isinstance(logo, dict) else logo
            if isinstance(logo, str) and not f.logo_url:
                f.logo_url = urljoin(url, logo)
        if homepage:
            jsonld_name = next((o["name"] for o in orgs if isinstance(o.get("name"), str)), None)
            f.name = jsonld_name or _site_name(tree)

        for a in tree.css("a[href]"):
            href = a.attributes.get("href") or ""
            if not f.linkedin_company_url and re.search(r"linkedin\.com/company/[\w-]+", href):
                f.linkedin_company_url = FieldValue(
                    value=href.split("?")[0], source="company_website",
                    source_url=url,  # validated to HttpUrl
                    retrieved_at=utcnow(), confidence=0.95)
        for link in tree.css('link[rel="alternate"]'):
            kind = link.attributes.get("type") or ""
            if ("rss" in kind or "atom" in kind) and (feed_href := link.attributes.get("href")):
                feed = urljoin(url, feed_href)
                if feed not in f.feed_urls:
                    f.feed_urls.append(feed)

        if any(k in path for k in PRESS_PATHS):
            known = {a.title for a in f.press_items}
            for t in tree.css("time[datetime]"):
                when = _parse_dt(t.attributes.get("datetime"))
                if when and (found := _dated_headline(t)) and found[0] not in known:
                    known.add(found[0])
                    f.press_items.append(Article(
                        title=found[0], url=urljoin(url, found[1]) if found[1] else url,
                        published_at=when, source="company_press_page"))

        for node in tree.css("script, style, noscript, template, svg"):
            node.decompose()
        body = tree.body
        if body is None:
            return
        text = body.text(separator="\n")

        if (m := REMOTE_RE.search(text)) and not any(s.type == "remote_policy" for s in f.signals):
            f.add_signal("remote_policy", f"Site describes the company as '{m.group(0)}'", url)

        office_nodes = tree.css("address")
        if any(k in path for k in OFFICE_PATHS):
            office_nodes += tree.css("h2, h3, h4, li")
        for node in office_nodes:
            snippet = node.text(separator=" ", strip=True)
            if len(snippet) <= 80:
                for c in sorted(parse_location(snippet)):
                    f.add_office(c)

        if any(k in path for k in TEAM_PATHS):
            lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
            known_people = {p.name for p in f.people}
            outsiders = False
            for name, title in zip(lines, lines[1:], strict=False):
                if len(name) <= 40 and not _is_name(name):  # a heading or label line
                    if OUTSIDERS_RE.search(name):
                        outsiders = True
                    elif STAFF_RE.search(name):
                        outsiders = False
                if (not outsiders and _is_name(name) and TITLE_RE.search(title)
                        and len(title) <= 80 and _own_role(title, f.name)
                        and name not in known_people and len(f.people) < 50):
                    known_people.add(name)
                    f.people.append(Person(name=name, title=title, source_url=url))
