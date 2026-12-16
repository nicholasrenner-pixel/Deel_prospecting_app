"""HR/payroll/ATS footprint from the site's outbound links, embeds and scripts, plus job-post text.

A Deel competitor in the stack sets competitor_in_use and a displacement signal.
"""

from __future__ import annotations

import re

from deel_signal.collectors.base import Findings
from deel_signal.core.http import Http

# tool -> pattern over URLs (links, iframes, script src) found on the company's site
URL_PATTERNS: dict[str, re.Pattern[str]] = {tool: re.compile(p, re.IGNORECASE) for tool, p in {
    "Greenhouse": r"greenhouse\.io", "Lever": r"[/.]lever\.co/", "Ashby": r"ashbyhq\.com",
    "Workable": r"workable\.com", "Workday": r"myworkdayjobs\.com|workday\.com",
    "BambooHR": r"bamboohr\.com", "HiBob": r"hibob\.com", "Personio": r"personio\.(de|com)",
    "Recruitee": r"recruitee\.com", "Teamtailor": r"teamtailor\.com",
    "SmartRecruiters": r"smartrecruiters\.com", "Rippling": r"rippling\.com",
    "Gusto": r"gusto\.com", "ADP": r"\badp\.com", "Justworks": r"justworks\.com",
    "Remote": r"//(www\.)?remote\.com", "Oyster": r"oysterhr\.com",
    "Papaya Global": r"papayaglobal\.com", "Velocity Global": r"velocityglobal\.com",
    "Multiplier": r"usemultiplier\.com", "G-P": r"globalization-partners\.com|//(www\.)?g-p\.com",
    "Deel": r"//([\w-]+\.)?deel\.com",
}.items()}

# tool -> pattern over job descriptions. Case-sensitive on purpose: "Remote" the vendor is only
# matched as Remote.com, and words like "multiplier" or "lever" are too common to trust.
TEXT_PATTERNS: dict[str, re.Pattern[str]] = {tool: re.compile(p) for tool, p in {
    "Rippling": r"\bRippling\b", "Gusto": r"\bGusto\b", "ADP": r"\bADP\b",
    "Workday": r"\bWorkday\b", "BambooHR": r"\bBambooHR\b", "HiBob": r"\bHiBob\b",
    "Personio": r"\bPersonio\b", "Justworks": r"\bJustworks\b", "Remote": r"\bRemote\.com\b",
    "Oyster": r"\bOyster HR\b|\boysterhr\b", "Papaya Global": r"\bPapaya Global\b",
    "Velocity Global": r"\bVelocity Global\b", "Multiplier": r"\busemultiplier\b",
    "G-P": r"\bGlobalization Partners\b", "Deel": r"\bDeel\b",
}.items()}

# In displacement priority: global-employment platforms first, then all-in-one HR suites.
COMPETITORS = ("Remote", "Oyster", "Papaya Global", "Velocity Global", "Multiplier", "G-P",
               "Rippling")


class TechStackCollector:
    name = "techstack"

    async def collect(self, f: Findings, http: Http) -> None:
        evidence: dict[str, tuple[str, str]] = {}  # tool -> (evidence URL, where we saw it)
        for url in f.outbound_urls:
            for tool, pat in URL_PATTERNS.items():
                if tool not in evidence and pat.search(url):
                    evidence[tool] = (url, "their website")
        for board in f.boards:  # a guessed board never appears among the site's links
            evidence.setdefault({"greenhouse": "Greenhouse", "lever": "Lever",
                                 "ashby": "Ashby"}[board.vendor], (f.website, "their job board"))
        for job in f.jobs:
            for tool, pat in TEXT_PATTERNS.items():
                if tool not in evidence and job.url and pat.search(job.description):
                    evidence[tool] = (job.url, "job posts")

        f.detected_hr_stack = sorted(evidence)
        competitor = next((c for c in COMPETITORS if c in evidence), None)
        f.competitor_in_use = competitor
        if competitor:
            url, where = evidence[competitor]
            f.add_signal("competitor_detected", f"{competitor} referenced in {where}", url)
        if "Deel" in evidence:
            f.notes.append("Deel already appears in their stack: treat as an expansion account.")
