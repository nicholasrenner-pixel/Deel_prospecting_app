"""Who to look for at an account: Deel's buyer personas, from job titles."""

from __future__ import annotations

import re

from deel_signal.core.models import Persona, Seniority

# Titles sent to providers as search filters (spec section 5).
PERSONA_TITLES: dict[Persona, list[str]] = {
    "CHRO/VP People": ["Chief People Officer", "CHRO", "VP People", "Head of People",
                       "VP Human Resources"],
    "People Ops": ["People Operations", "HR Manager", "HR Business Partner", "Global Mobility"],
    "Talent/Recruiting": ["Head of Talent", "Talent Acquisition", "Recruiting Manager"],
    "CFO/Finance": ["CFO", "VP Finance", "Controller", "Head of Payroll"],
    "Founder/CEO": ["Founder", "Co-founder", "CEO"],
    "IT": ["Head of IT", "IT Manager", "IT Director"],
}
SEARCH_SENIORITIES: list[Seniority] = ["C-level", "VP", "Director", "Manager"]

# First match wins, so the specific patterns come before the broad ones.
_RULES: list[tuple[Persona, re.Pattern[str]]] = [
    ("Founder/CEO", re.compile(r"\b(co-?founder|founder|ceo|chief executive)\b", re.I)),
    ("CFO/Finance", re.compile(r"\b(cfo|chief financial|finance|financial|controller|payroll|"
                               r"accounting)\b", re.I)),
    ("Talent/Recruiting", re.compile(r"\b(talent|recruit\w*)\b", re.I)),
    ("People Ops", re.compile(r"\b(people operations|people ops|hr (manager|business partner|"
                              r"generalist|operations)|hrbp|global mobility|human resources "
                              r"manager)\b", re.I)),
    ("CHRO/VP People", re.compile(r"\b(chro|chief (people|human resources|hr)|people|human "
                                  r"resources|hr)\b", re.I)),
    ("IT", re.compile(r"(\bIT\b|\b(cio|chief information|information technology)\b)")),
]
_SENIORITY: list[tuple[Seniority, re.Pattern[str]]] = [
    ("C-level", re.compile(r"\b(chief|c[efhit]o|chro|founder|co-?founder|president)\b", re.I)),
    ("VP", re.compile(r"\b(vp|svp|evp|vice president)\b", re.I)),
    ("Director", re.compile(r"\b(head|director)\b", re.I)),
    ("Manager", re.compile(r"\b(manager|lead|partner|controller)\b", re.I)),
]


def classify_persona(title: str) -> Persona | None:
    return next((p for p, rx in _RULES if rx.search(title)), None)


def seniority_of(title: str) -> Seniority:
    return next((s for s, rx in _SENIORITY if rx.search(title)), "IC")


def search_titles(employee_count: int | None, small_company_max: int) -> list[str]:
    """Founders are the buyer only at small companies (unknown size counts as not small)."""
    small = employee_count is not None and employee_count < small_company_max
    return [t for p, titles in PERSONA_TITLES.items() if small or p != "Founder/CEO"
            for t in titles]
