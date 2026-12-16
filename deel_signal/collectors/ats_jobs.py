"""Public job-board APIs (Greenhouse, Lever, Ashby): the strongest Deel signal.

From the postings we derive: countries hiring in, countries with no local entity (hiring there,
not the HQ, no office on the website = likely EOR opportunity), contractor-heavy hiring, and
new HR/People leadership roles (a new buyer with budget). Tool mentions are left to techstack.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pycountry
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from deel_signal.collectors.base import Board, Findings, Job
from deel_signal.collectors.locations import parse_location
from deel_signal.core.http import Http
from deel_signal.core.scoring import country_list

TTL = timedelta(hours=6)
BOARD_PATTERNS = {
    "greenhouse": [re.compile(r"greenhouse\.io/.*?[?&]for=([\w-]+)"),
                   re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?!embed\b)([\w-]+)")],
    "lever": [re.compile(r"jobs\.(eu\.)?lever\.co/([\w.-]+)")],
    "ashby": [re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)")],
}
PUBLIC_URL = {"greenhouse": "https://job-boards.greenhouse.io/{t}",
              "lever": "https://jobs.lever.co/{t}", "ashby": "https://jobs.ashbyhq.com/{t}"}

CONTRACT_TYPE_RE = re.compile(r"contract|freelance|temporary", re.IGNORECASE)
CONTRACT_TEXT_RE = re.compile(r"\b(contractor|freelance(r)?|1099|b2b contract|independent "
                              r"contractor)\b", re.IGNORECASE)
CONTRACT_TITLE_RE = re.compile(r"\b(contract(or)?|freelance)\b", re.IGNORECASE)
HR_LEADER_RE = re.compile(
    r"\b(chief (people|human resources|talent)( officer)?|chro|head of (people|hr|human "
    r"resources|talent|people operations|global mobility)|(vp|vice president),? (of )?(people|hr|"
    r"human resources|talent)|director,? (of )?(people|hr|human resources|people operations))\b",
    re.IGNORECASE)
MAX_LEADER_SIGNALS = 3


def find_boards(urls: list[str]) -> list[Board]:
    boards: dict[tuple[str, str], Board] = {}
    for url in urls:
        for vendor, patterns in BOARD_PATTERNS.items():
            for pat in patterns:
                if m := pat.search(url):
                    eu = vendor == "lever" and bool(m.group(1))
                    token = m.group(m.lastindex or 1)
                    boards.setdefault((vendor, token.lower()), Board(vendor=vendor, token=token,
                                                                      eu=eu))
                    break
    return list(boards.values())


def _text(raw_html: str) -> str:
    return HTMLParser(html.unescape(raw_html or "")).text(separator=" ", strip=True)[:6000]


def _dt(value: Any) -> datetime | None:
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdigit()):
        return datetime.fromtimestamp(int(value) / 1000, UTC)  # Lever: epoch millis
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _country_code(value: Any) -> set[str]:
    code = value.upper() if isinstance(value, str) else ""
    if len(code) == 2 and pycountry.countries.get(alpha_2=code):
        return {code}
    return parse_location(value) if isinstance(value, str) else set()


def parse_greenhouse(data: dict[str, Any]) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        countries = parse_location(loc)
        if not countries:  # fall back to the offices the posting is attached to
            for office in j.get("offices", []):
                countries |= parse_location(office.get("location") or office.get("name"))
        jobs.append(Job(title=j.get("title", ""), location=loc, countries=sorted(countries),
                        remote="remote" in loc.lower(), url=j.get("absolute_url"),
                        posted_at=_dt(j.get("first_published") or j.get("updated_at")),
                        description=_text(j.get("content", "")), source="greenhouse_api"))
    return jobs


def parse_lever(data: list[dict[str, Any]]) -> list[Job]:
    jobs = []
    for j in data:
        cats = j.get("categories") or {}
        loc = cats.get("location") or ""
        countries = _country_code(j.get("country"))
        for each in cats.get("allLocations") or [loc]:
            countries |= parse_location(each)
        desc = " ".join([j.get("descriptionPlain", ""), j.get("additionalPlain", "")]
                        + [_text(x.get("content", "")) for x in j.get("lists", [])])
        jobs.append(Job(title=j.get("text", ""), location=loc, countries=sorted(countries),
                        employment_type=cats.get("commitment"),
                        remote=j.get("workplaceType") == "remote" or "remote" in loc.lower(),
                        url=j.get("hostedUrl"), posted_at=_dt(j.get("createdAt")),
                        description=desc[:6000], source="lever_api"))
    return jobs


def parse_ashby(data: dict[str, Any]) -> list[Job]:
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        secondary = j.get("secondaryLocations") or []
        locs = [j.get("location") or ""] + [s.get("location") or "" for s in secondary]
        addresses = [j.get("address")] + [s.get("address") for s in secondary]
        countries: set[str] = set()
        for a in addresses:
            if isinstance(a, dict):
                countries |= _country_code((a.get("postalAddress") or {}).get("addressCountry"))
        for loc in locs:
            countries |= parse_location(loc)
        jobs.append(Job(title=j.get("title", ""), location=", ".join(x for x in locs if x),
                        countries=sorted(countries), employment_type=j.get("employmentType"),
                        remote=bool(j.get("isRemote")), url=j.get("jobUrl"),
                        posted_at=_dt(j.get("publishedAt")),
                        description=(j.get("descriptionPlain") or "")[:6000], source="ashby_api"))
    return jobs


async def fetch_board(http: Http, board: Board) -> list[Job] | None:
    """The board's jobs, or None if the board doesn't exist or doesn't answer with JSON."""
    try:
        return await _fetch_board(http, board)
    except ValueError:  # json.JSONDecodeError: an HTML error page instead of the API
        return None


async def _fetch_board(http: Http, board: Board) -> list[Job] | None:
    t = board.token
    if board.vendor == "greenhouse":
        r = await http.get(f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs",
                           params={"content": "true"}, source="greenhouse_api", ttl=TTL)
        return parse_greenhouse(json.loads(r.text)) if r.ok else None
    if board.vendor == "lever":
        host = "api.eu.lever.co" if board.eu else "api.lever.co"
        r = await http.get(f"https://{host}/v0/postings/{t}", params={"mode": "json"},
                           source="lever_api", ttl=TTL)
        data = json.loads(r.text) if r.ok else None
        return parse_lever(data) if isinstance(data, list) else None
    r = await http.get(f"https://api.ashbyhq.com/posting-api/job-board/{t}",
                       source="ashby_api", ttl=TTL)
    return parse_ashby(json.loads(r.text)) if r.ok else None


def is_contractor(j: Job) -> bool:
    return bool((j.employment_type and CONTRACT_TYPE_RE.search(j.employment_type))
                or CONTRACT_TITLE_RE.search(j.title) or CONTRACT_TEXT_RE.search(j.description))


def _mentions_company(jobs: list[Job], f: Findings) -> bool:
    """A guessed board token must be confirmed: some posting names the company or its domain."""
    needles = {f.domain.lower()} | ({f.name.lower()} if f.name else set())
    return any(n in (j.description + " " + (j.url or "")).lower() for j in jobs for n in needles)


class AtsJobsCollector:
    name = "ats_jobs"

    async def collect(self, f: Findings, http: Http) -> None:
        f.boards = find_boards(f.outbound_urls)
        jobs: list[Job] = []
        for board in f.boards:
            jobs += await fetch_board(http, board) or []
        if not f.boards:
            jobs = await self._guess(f, http)
        f.jobs = jobs
        if not jobs:
            f.notes.append("No public Greenhouse, Lever or Ashby job board found.")
            return
        self._analyze(f)

    async def _guess(self, f: Findings, http: Http) -> list[Job]:
        """No board link on the site (often a JS widget): try the obvious tokens."""
        label = f.domain.split(".")[0]
        tokens = list(dict.fromkeys([label, re.sub(r"[^a-z0-9]", "", (f.name or "").lower())]))
        for token in filter(None, tokens):
            for vendor in ("greenhouse", "lever", "ashby"):
                board = Board(vendor=vendor, token=token)
                jobs = await fetch_board(http, board)
                if jobs and _mentions_company(jobs, f):
                    f.boards = [board]
                    f.notes.append(f"Found the {vendor.title()} board by its likely name "
                                   f"'{token}' and confirmed it mentions the company.")
                    return jobs
        return []

    @staticmethod
    def _analyze(f: Findings) -> None:
        board = f.boards[0]
        board_url = PUBLIC_URL[board.vendor].format(t=board.token)
        by_country = Counter(c for j in f.jobs for c in j.countries)
        f.open_roles_by_country = dict(by_country.most_common())
        ranked = [c for c, _ in by_country.most_common()]

        if len(ranked) >= 2:
            f.add_signal("intl_hiring", f"{len(f.jobs)} open roles across {len(ranked)} countries",
                         board_url, countries=ranked)
        if f.hq_country is None and ranked:
            f.hq_country = ranked[0]
            f.notes.append(f"HQ isn't published on the site; assumed {ranked[0]}, where most "
                           f"roles are.")
        known = set(f.office_countries) | {f.hq_country}
        if gap := [c for c in ranked if c not in known]:
            f.add_signal("new_country", f"{len(gap)} hiring countries have no local office "
                         f"({country_list(gap)})", board_url, countries=gap)

        contractors = [j for j in f.jobs if is_contractor(j)]
        if len(contractors) >= 2 and len(contractors) >= 0.15 * len(f.jobs):
            f.add_signal("contractor_heavy", f"{len(contractors)} of {len(f.jobs)} open roles are "
                         f"contractor or freelance", contractors[0].url or board_url)

        leaders = [j for j in f.jobs if HR_LEADER_RE.search(j.title)]
        for j in leaders[:MAX_LEADER_SIGNALS]:
            f.add_signal("hr_leader_hired", f"Posting a {j.title} role", j.url or board_url,
                         detected_at=j.posted_at)
