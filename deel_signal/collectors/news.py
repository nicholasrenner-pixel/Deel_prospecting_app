"""Funding, expansion, exec-hire and compliance news, classified by keyword rules.

Sources are first-party: the company's own RSS/Atom feeds (robots.txt applies) and the dated
headlines the crawler found on its press pages. Google News RSS is not used: its robots.txt
disallows automated access. A licensed news API plugs in as another NewsSource.
shortcut: keyword classification; the AI layer (Phase 5) can replace classify() with Claude.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Protocol

import httpx

from deel_signal.collectors.base import Article, Findings
from deel_signal.collectors.locations import parse_location
from deel_signal.collectors.website import load_robots
from deel_signal.core.config import CRAWLER_TOKEN
from deel_signal.core.http import ForbiddenHostError, Http
from deel_signal.core.models import utcnow

MAX_AGE = timedelta(days=365)
MAX_FEEDS = 3
ATOM = "{http://www.w3.org/2005/Atom}"

FUNDING_RE = re.compile(r"\b(raises?|raised|secures?|secured|closes?|closed|lands?|announces?)\b"
                        r".*?([$€£])\s?(\d+(?:\.\d+)?)\s?(m|mn|million|b|bn|billion)\b",
                        re.IGNORECASE)
STAGE_RE = re.compile(r"\b(pre-seed|seed|series [a-h]|growth)\b", re.IGNORECASE)
EXPANSION_RE = re.compile(r"\b(expands?|expansion|launch(es)? in|opens?|enters?|arrives? in)\b",
                          re.IGNORECASE)
ACQUISITION_RE = re.compile(r"\b(acquires?|acquired|acquisition of|merges? with)\b", re.IGNORECASE)
LAYOFF_RE = re.compile(r"\b(layoffs?|lays off|job cuts|restructur\w+|hiring freeze)\b",
                       re.IGNORECASE)
PEOPLE_EXEC_RE = re.compile(r"\b(appoints?|names?|hires?|welcomes?|promotes?)\b.*\b(chief people|"
                            r"chief human|chro|head of people|vp,? people|people officer)\b",
                            re.IGNORECASE)
COMPLIANCE_RE = re.compile(r"\b(fined|penalty|lawsuit|sued|misclassification|regulator\w*|"
                           r"investigation|tax authority)\b", re.IGNORECASE)


def classify(title: str) -> tuple[str | None, dict[str, str]]:
    """('funding', {'amount': '$48M', 'stage': 'Series B'}) or (None, {})."""
    if m := FUNDING_RE.search(title):
        unit = "B" if m.group(4).lower().startswith("b") else "M"
        details = {"amount": f"{m.group(2)}{m.group(3)}{unit}"}
        if s := STAGE_RE.search(title):
            details["stage"] = s.group(1).title()
        return "funding", details
    if PEOPLE_EXEC_RE.search(title):
        return "people_exec", {}
    if ACQUISITION_RE.search(title):
        return "acquisition", {}
    if LAYOFF_RE.search(title):
        return "layoffs", {}
    if COMPLIANCE_RE.search(title):
        return "compliance", {}
    if EXPANSION_RE.search(title) and parse_location(title):
        return "expansion", {}
    return None, {}


def _parse_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)  # RSS: RFC 822
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(raw.strip())  # Atom: RFC 3339
        except ValueError:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def parse_feed(xml_text: str) -> list[tuple[str, str, datetime]]:
    """(title, link, published) from RSS 2.0 or Atom.

    ElementTree never fetches external entities, and the expat bundled with Python 3.11+
    rejects entity-expansion ("billion laughs") payloads; Http also caps the body at 2 MB.
    """
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    items = []
    for item in root.iter("item"):
        items.append((item.findtext("title"), item.findtext("link"),
                      _parse_date(item.findtext("pubDate"))))
    for entry in root.iter(f"{ATOM}entry"):
        link = entry.find(f"{ATOM}link")
        items.append((entry.findtext(f"{ATOM}title"),
                      link.get("href") if link is not None else None,
                      _parse_date(entry.findtext(f"{ATOM}published")
                                  or entry.findtext(f"{ATOM}updated"))))
    return [(t.strip(), u.strip(), d) for t, u, d in items if t and u and d]


class NewsSource(Protocol):
    name: str

    async def fetch(self, f: Findings, http: Http) -> list[Article]: ...


class CompanyFeeds:
    """RSS/Atom feeds the company links from its own pages."""

    name = "company_feed"

    async def fetch(self, f: Findings, http: Http) -> list[Article]:
        out: list[Article] = []
        robots = await load_robots(http, f.domain)
        for url in f.feed_urls[:MAX_FEEDS]:
            if not robots.can_fetch(CRAWLER_TOKEN, url):
                f.notes.append(f"robots.txt asks us not to read the feed {url}")
                continue
            try:
                r = await http.get(url, source=self.name, ttl=timedelta(hours=6))
            except (httpx.HTTPError, ForbiddenHostError):
                continue
            if r.ok:
                out += [Article(title=t, url=u, published_at=d, source=self.name)
                        for t, u, d in parse_feed(r.text)]
        return out


class NewsCollector:
    name = "news"

    def __init__(self, sources: list[NewsSource] | None = None) -> None:
        self.sources: list[NewsSource] = sources if sources is not None else [CompanyFeeds()]

    async def collect(self, f: Findings, http: Http) -> None:
        articles = list(f.press_items)
        for source in self.sources:
            articles += await source.fetch(f, http)
        cutoff = utcnow() - MAX_AGE
        seen: set[str] = set()
        f.articles = []
        for a in sorted(articles, key=lambda a: a.published_at, reverse=True):
            if a.published_at >= cutoff and a.title.lower() not in seen:
                seen.add(a.title.lower())
                f.articles.append(a)
        self._signals(f)

    @staticmethod
    def _signals(f: Findings) -> None:
        funded = False
        for a in f.articles:  # newest first
            kind, details = classify(a.title)
            if kind == "funding" and not funded:
                funded = True
                stage = details.get("stage")
                f.funding_stage = stage
                f.last_funding_date = a.published_at.date()
                what = f"a {details['amount']} {stage}" if stage else details["amount"]
                f.add_signal("funding", f"Raised {what}", a.url, detected_at=a.published_at)
            elif kind == "people_exec":
                f.add_signal("hr_leader_hired", a.title, a.url, detected_at=a.published_at)
            elif kind == "acquisition":
                f.add_signal("headcount_growth", f"Acquisition news: {a.title}", a.url,
                             detected_at=a.published_at)
            elif kind == "compliance":
                f.add_signal("compliance_event", a.title, a.url, detected_at=a.published_at)
            elif kind == "expansion":
                countries = sorted(parse_location(a.title) - {f.hq_country})
                if countries:
                    f.add_signal("new_country", f"Expansion news: {a.title}", a.url,
                                 detected_at=a.published_at, countries=countries)
            elif kind == "layoffs":  # a red flag, not a reason to stop: see scoring.red_flags
                f.add_signal("hiring_freeze", f"Layoffs reported: {a.title}", a.url,
                             detected_at=a.published_at)
