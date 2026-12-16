"""What collectors share: the Findings they fill in, and the Collector protocol.

Collectors run in order and build on each other's findings (the ATS collector reads the board
links the website crawler found), so they share one Findings object instead of returning results.
New sources plug in by implementing Collector and joining the list in enrichment/pipeline.py.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Protocol

from pydantic import BaseModel

from deel_signal.core.http import Http
from deel_signal.core.models import FieldValue, Signal, SignalType, utcnow


class CollectorError(Exception):
    """A stage failed in a way the user should see, e.g. 'robots.txt disallows the site'."""


class Board(BaseModel):
    vendor: str  # greenhouse | lever | ashby
    token: str
    eu: bool = False


class Job(BaseModel):
    title: str
    location: str = ""
    countries: list[str] = []  # ISO-3166 alpha-2
    employment_type: str | None = None
    remote: bool = False
    url: str | None = None
    posted_at: datetime | None = None
    description: str = ""
    source: str  # greenhouse_api | lever_api | ashby_api


class Article(BaseModel):
    title: str
    url: str
    published_at: datetime
    source: str  # company_feed | company_press_page


class Person(BaseModel):
    """A leader the company publishes on its own site. Becomes a Contact in Phase 4."""

    name: str
    title: str
    source_url: str


class Findings(BaseModel):
    domain: str
    website: str
    name: str | None = None
    logo_url: str | None = None
    hq_country: str | None = None
    hq_state: str | None = None  # US state code
    office_countries: list[str] = []
    employee_count: int | None = None
    linkedin_company_url: FieldValue | None = None
    pages: list[str] = []  # URLs crawled
    outbound_urls: list[str] = []  # external links, iframes and scripts seen on the site
    feed_urls: list[str] = []
    press_items: list[Article] = []
    people: list[Person] = []
    boards: list[Board] = []
    jobs: list[Job] = []
    open_roles_by_country: dict[str, int] = {}
    articles: list[Article] = []
    funding_stage: str | None = None
    last_funding_date: date | None = None
    detected_hr_stack: list[str] = []
    competitor_in_use: str | None = None
    signals: list[Signal] = []
    notes: list[str] = []  # non-fatal findings worth showing the SDR

    def add_signal(self, type_: SignalType, description: str, evidence_url: str,
                   detected_at: datetime | None = None, countries: list[str] | None = None) -> None:
        self.signals.append(Signal(
            type=type_, description=description,
            evidence_url=evidence_url,  # validated to HttpUrl
            detected_at=detected_at or utcnow(), countries=countries or []))

    def add_office(self, country: str) -> None:
        if country not in self.office_countries:
            self.office_countries.append(country)


class Collector(Protocol):
    name: str

    async def collect(self, f: Findings, http: Http) -> None: ...
