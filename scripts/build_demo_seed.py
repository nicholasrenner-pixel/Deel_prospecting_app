"""Generate deel_signal/data/demo_seed.json: 25 fictional companies and their contacts.

Deterministic (fixed RNG seed and anchor date). Everything is fictional on purpose:
- domains use the reserved .example TLD (RFC 2606), so nothing points at a real company;
- LinkedIn URLs use linkedin.example, so no link can land on a real person's profile;
- phones only come from ranges reserved for fiction: NANP 555-01xx (US/CA), Ofcom drama
  numbers (GB) and ACMA's 0491 570 range (AU). Contacts elsewhere get no phone.

Run: make seed-json
"""

from __future__ import annotations

import json
import random
import re
import unicodedata
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from deel_signal.core.compliance import field_sources, lawful_basis, region_rule
from deel_signal.core.models import (
    AccountState,
    AccountStatus,
    Company,
    Contact,
    EnrichmentJob,
    FieldValue,
    Handoff,
    Signal,
    Touch,
)
from deel_signal.core.scoring import country_list, no_office
from deel_signal.enrichment.phone_normalize import normalize_phone

ANCHOR = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)  # seed.py shifts every date to "now"
OUT = Path(__file__).resolve().parents[1] / "deel_signal" / "data" / "demo_seed.json"
rng = random.Random(42)

# name, industry, hq, employees, offices, open roles by country, funding (stage, amount, days ago),
# competitor, HR stack, remote-first, HR leader (days ago, text), contractor-heavy, extra signals
PROFILES: list[dict[str, Any]] = [
    # --- strong fit, strong intent
    dict(name="Lumora Pay", industry="Fintech", hq="GB", emp=410, offices=["GB"],
         roles={"GB": 6, "PL": 4, "PT": 3, "BR": 3, "IN": 2, "ZA": 2},
         funding=("Series B", "$48M", 47), competitor="Remote",
         stack=["Greenhouse", "HiBob", "Remote"], remote=True,
         hr=(14, "Posted a Head of People role"), contractor=True),
    dict(name="Quillstack", state="CA", industry="Devtools", hq="US", emp=220, offices=["US"],
         roles={"US": 5, "CA": 2, "DE": 3, "AR": 2, "PH": 2, "KE": 1},
         funding=("Series A", "$22M", 30), competitor="Oyster",
         stack=["Ashby", "Gusto", "Oyster"], remote=True,
         hr=(9, "Posted a VP People role"), contractor=True),
    dict(name="Brightfjord Games", industry="Gaming", hq="SE", emp=350, offices=["SE"],
         roles={"SE": 4, "PL": 5, "UA": 3, "ES": 2, "BR": 2, "CA": 1},
         funding=("Series B", "$60M", 75), stack=["Workable", "BambooHR"], remote=True,
         contractor=True,
         extra=[("compliance_event", "Local press covered a contractor misclassification review",
                 40, [])]),
    dict(name="Tidewell Health", state="MA",
         industry="Healthtech", hq="US", emp=780, offices=["US", "IE"],
         roles={"US": 14, "IE": 3, "IN": 6, "PH": 4, "MX": 3, "CO": 2},
         funding=("Series C", "$110M", 100), competitor="Velocity Global",
         stack=["Greenhouse", "Workday", "Velocity Global"],
         hr=(20, "Hired a new Chief People Officer"),
         extra=[("headcount_growth", "Headcount up 38% in 12 months", 25, [])]),
    dict(name="Kestrel Ledger", industry="Fintech", hq="SG", emp=160, offices=["SG"],
         roles={"SG": 3, "ID": 4, "VN": 3, "PH": 2, "IN": 3, "AU": 1},
         funding=("Series A", "$18M", 55), competitor="Multiplier",
         stack=["Lever", "Multiplier"], remote=True, contractor=True),
    dict(name="Orchard Loop", state="NY", industry="E-commerce", hq="US", emp=290,
         offices=["US"], roles={"US": 4, "DE": 3, "ES": 3, "PT": 2, "GR": 2, "RO": 2},
         funding=("Series B", "$35M", 90), competitor="Papaya Global",
         stack=["Ashby", "Papaya Global"], remote=True,
         hr=(5, "Posted a Head of People Operations role")),
    dict(name="Vantapay", industry="Fintech", hq="BR", emp=520, offices=["BR", "MX"],
         roles={"BR": 8, "MX": 4, "CO": 3, "AR": 3, "US": 2, "ES": 2},
         funding=("Series C", "$72M", 110), stack=["Greenhouse", "Rippling"],
         hr=(30, "Hired a new VP People"), contractor=True),
    dict(name="Cobaltline AI", industry="AI", hq="CA", emp=140, offices=["CA"],
         roles={"CA": 4, "US": 3, "GB": 2, "IN": 4, "NG": 2, "PK": 2},
         funding=("Series A", "$15M", 20), competitor="Remote",
         stack=["Ashby", "Rippling", "Remote"], remote=True,
         hr=(12, "Posted a Head of Talent role"), contractor=True),
    # --- mixed
    dict(name="Fernhollow Commerce", state="NY", industry="E-commerce", hq="US", emp=1500,
         offices=["US", "IE", "DE"], roles={"US": 10, "DE": 3, "IE": 2, "PL": 4},
         stack=["Workday", "Greenhouse"]),
    dict(name="Saltmarsh Analytics", state="CO", industry="SaaS", hq="US", emp=95,
         offices=["US"], roles={"US": 3, "DE": 1}, funding=("Series A", "$12M", 150),
         stack=["Personio", "Workable"], remote=True),
    dict(name="Pinecrest Robotics", state="PA", industry="Robotics", hq="US", emp=430,
         offices=["US", "DE", "JP"], roles={"US": 8, "DE": 2, "JP": 2, "KR": 1},
         funding=("Series B", "$55M", 200), competitor="G-P", stack=["Lever", "ADP", "G-P"]),
    dict(name="Halcyon Learn", state="UT", industry="Edtech", hq="US", emp=260,
         offices=["US"], roles={"US": 5, "NZ": 2, "PH": 3, "IN": 2}, stack=["Workable", "Gusto"],
         remote=True, contractor=True),
    dict(name="Marigold Studio", state="NY", industry="SaaS", hq="US", emp=180,
         offices=["US", "IL"], roles={"IL": 6, "US": 2, "PL": 2}, funding=("Series A", "$20M", 130),
         stack=["Greenhouse", "HiBob"], hr=(40, "Posted a Head of People role")),
    dict(name="Ironbark Security", state="VA", industry="Cybersecurity", hq="US", emp=2600,
         offices=["US", "GB", "IN", "IL"], roles={"US": 30, "GB": 5, "IN": 12, "IL": 4, "PL": 3},
         funding=("Series E", "$200M", 80), stack=["Workday", "Greenhouse"]),
    dict(name="Copperleaf Foods", state="OR",
         industry="E-commerce", hq="US", emp=75, offices=["US"],
         roles={"US": 3, "CA": 1, "MX": 1}, funding=("Seed", "$6M", 60), stack=["Gusto"]),
    dict(name="Glasswing Bio", state="MA", industry="Biotech", hq="US", emp=300,
         offices=["US", "CH"], roles={"US": 5, "CH": 2, "GB": 2, "DE": 2},
         funding=("Series B", "$90M", 45), stack=["Workday", "Lever"]),
    dict(name="Driftwood Media", state="CA", industry="Media", hq="US", emp=120,
         offices=["US"], roles={"US": 3, "PT": 2, "MX": 2, "AR": 1}, stack=["Workable", "Gusto"],
         remote=True, contractor=True),
    dict(name="Wrenfield Climate", state="CO", industry="Climate tech", hq="US", emp=38,
         offices=["US"], roles={"US": 2, "DE": 1, "NL": 1}, funding=("Seed", "$4M", 25),
         stack=["Workable"], remote=True, contractor=True),
    # --- weak fit: makes the ranking mean something
    dict(name="Stonegate Manufacturing", state="OH", industry="Manufacturing", hq="US", emp=2900,
         offices=["US"], roles={"US": 12}, stack=["ADP", "Workday"]),
    dict(name="Bramblewood Bakery Co", state="VT", industry="Food & beverage", hq="US", emp=30,
         offices=["US"], roles={"US": 2}, stack=["Gusto"]),
    dict(name="Redfern Legal", state="IL", industry="Legal services", hq="US", emp=45,
         offices=["US"], roles={"US": 1}, stack=["Paychex"]),
    dict(name="Larkspur Dental Group", state="TX", industry="Healthcare services", hq="US", emp=900,
         offices=["US"], roles={"US": 20}, stack=["ADP"]),
    dict(name="Ashgrove Property", state="AZ", industry="Real estate", hq="US", emp=60,
         offices=["US"], roles={"US": 2}, stack=["Paychex"]),
    dict(name="Moonrise Hostels", state="FL", industry="Hospitality", hq="US", emp=140,
         offices=["US", "MX"], roles={"US": 3, "MX": 2}, stack=["ADP"]),
    dict(name="Thistle & Pine Interiors", state="NC",
         industry="Retail", hq="US", emp=18, offices=["US"],
         roles={"US": 1}, stack=["Gusto"]),
]

# Fictional first/last name pools by country (combined at random).
NAMES: dict[str, tuple[list[str], list[str]]] = {
    "US": (["Jordan", "Maya", "Ethan", "Priya", "Marcus", "Olivia", "Daniel", "Grace"],
           ["Hale", "Okafor", "Brennan", "Shah", "Whitaker", "Delgado", "Monroe", "Kim"]),
    "GB": (["Harriet", "Oliver", "Amara", "Callum", "Freya", "Rhys", "Imogen", "Tobias"],
           ["Ashworth", "Pemberton", "Adeyemi", "Fletcher", "Holloway", "Marsh", "Kaur", "Lyle"]),
    "CA": (["Chloe", "Liam", "Noor", "Gabriel", "Avery", "Mathieu", "Sienna", "Owen"],
           ["Tremblay", "MacLeod", "Haddad", "Gagnon", "Fraser", "Bouchard", "Chen", "Wright"]),
    "AU": (["Lachlan", "Matilda", "Isla", "Hamish", "Ruby", "Angus", "Zara", "Jack"],
           ["Kowalski", "Nguyen", "Fitzgerald", "Barton", "Ellison", "Tran", "Hughes", "Doyle"]),
    "SE": (["Elin", "Oskar", "Saga", "Viktor", "Linnea", "Axel", "Maja", "Hugo"],
           ["Lindqvist", "Bergström", "Nyberg", "Holm", "Sjöberg", "Ek", "Dahl", "Lund"]),
    "NL": (["Sanne", "Daan", "Femke", "Joris", "Lotte", "Bram", "Noor", "Sem"],
           ["de Vries", "Bakker", "Visser", "Smit", "Mulder", "van Dijk", "Bos", "Kok"]),
    "BR": (["Beatriz", "Rafael", "Larissa", "Thiago", "Camila", "Gustavo", "Isabela", "Lucas"],
           ["Almeida", "Carvalho", "Ribeiro", "Moreira", "Teixeira", "Barros", "Pinto", "Rocha"]),
    "SG": (["Wei Ling", "Darren", "Aisyah", "Ravi", "Jia Hui", "Marcus", "Priyanka", "Ethan"],
           ["Tan", "Lim", "Rahman", "Nair", "Goh", "Ong", "Menon", "Chua"]),
    "DE": (["Lena", "Jonas", "Hannah", "Felix", "Clara", "Moritz", "Sophie", "Lukas"],
           ["Hoffmann", "Becker", "Krüger", "Schulz", "Vogel", "Neumann", "Brandt", "Keller"]),
    "IL": (["Noa", "Itai", "Maya", "Yonatan", "Shira", "Omer", "Tamar", "Eitan"],
           ["Levi", "Mizrahi", "Peretz", "Friedman", "Avraham", "Shapiro", "Ben-David", "Katz"]),
    "CH": (["Laura", "Nico", "Anna", "Luca", "Mia", "Jan", "Elena", "Matteo"],
           ["Meier", "Brunner", "Baumann", "Gerber", "Frei", "Huber", "Steiner", "Moser"]),
    "ES": (["Lucía", "Pablo", "Carmen", "Álvaro", "Marta", "Diego", "Paula", "Javier"],
           ["García", "Navarro", "Ortega", "Romero", "Castillo", "Molina", "Serrano", "Vidal"]),
    "PT": (["Inês", "Tiago", "Mariana", "Duarte", "Beatriz", "Rui", "Sofia", "Gonçalo"],
           ["Silva", "Ferreira", "Santos", "Costa", "Oliveira", "Martins", "Sousa", "Lopes"]),
    "DK": (["Freja", "Mads", "Ida", "Rasmus", "Sofie", "Emil", "Clara", "Magnus"],
           ["Jensen", "Nielsen", "Hansen", "Pedersen", "Andersen", "Larsen", "Madsen", "Kjær"]),
}

# (persona, title, seniority), in rough priority order
ROLES = [
    ("CHRO/VP People", "Chief People Officer", "C-level"),
    ("CHRO/VP People", "VP People", "VP"),
    ("People Ops", "Director of People Operations", "Director"),
    ("People Ops", "HR Business Partner", "Manager"),
    ("People Ops", "Global Mobility Lead", "Manager"),
    ("Talent/Recruiting", "Head of Talent", "Director"),
    ("Talent/Recruiting", "Talent Acquisition Manager", "Manager"),
    ("CFO/Finance", "CFO", "C-level"),
    ("CFO/Finance", "VP Finance", "VP"),
    ("CFO/Finance", "Head of Payroll", "Manager"),
    ("IT", "Head of IT", "Director"),
]

AREA = {"US": ["212", "415", "512", "646", "206", "312"], "CA": ["416", "604", "514"]}


def slug(text: str) -> str:
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", ascii_.lower())


def next_id() -> UUID:
    """Seeded UUIDs: ids stay stable across regenerations, so links and cached AI output survive."""
    return UUID(int=rng.getrandbits(128), version=4)


def ago(days: float) -> datetime:
    return ANCHOR - timedelta(days=days)


def url(domain: str, path: str = "") -> str:
    return f"https://{domain}{path}"


def fictional_phone(country: str) -> tuple[str, str] | None:
    """(E.164 number, line type) from a range reserved for fiction, else None."""
    n = rng.randint(0, 99)
    if country in AREA:
        return f"+1{rng.choice(AREA[country])}55501{n:02d}", rng.choice(["office", "direct_dial"])
    if country == "GB":
        return (f"+442079460{rng.randint(0, 999):03d}", "office") if rng.random() < 0.6 else (
            f"+447700900{rng.randint(0, 999):03d}", "mobile")
    if country == "AU":
        return f"+61491570{rng.randint(110, 159)}", "mobile"
    return None


def build_company(p: dict[str, Any]) -> Company:
    domain = f"{slug(p['name'])}.example"
    careers = url(domain, "/careers")
    roles: dict[str, int] = p["roles"]
    total_roles = sum(roles.values())
    signals: list[Signal] = []

    def sig(type_: str, desc: str, days: float, evidence: str, countries: list[str]) -> None:
        signals.append(Signal(id=next_id(), type=type_, description=desc, evidence_url=evidence,
                              detected_at=ago(days), countries=countries))

    if len(roles) > 1:
        sig("intl_hiring", f"{total_roles} open roles across {len(roles)} countries",
            rng.randint(2, 10), careers, sorted(roles))
    gap = sorted(set(roles) - set(p["offices"]) - {p["hq"]}, key=lambda k: (-roles[k], k))
    if gap:
        sig("new_country", f"{no_office(len(gap))} "
            f"({country_list(gap)})",
            rng.randint(4, 30), careers, gap)
    if f := p.get("funding"):
        stage, amount, days = f
        sig("funding", f"Raised a {amount} {stage}", days, url(domain, "/press"), [])
    if h := p.get("hr"):
        sig("hr_leader_hired", h[1], h[0], careers if "Posted" in h[1] else url(domain, "/press"),
            [])
    if c := p.get("competitor"):
        sig("competitor_detected", f"{c} referenced in job posts and careers pages",
            rng.randint(10, 60), careers, [])
    if p.get("contractor"):
        n = max(2, total_roles // 4)
        sig("contractor_heavy", f"{n} of {total_roles} open roles are contractor or freelance",
            rng.randint(5, 25), careers, [])
    if p.get("remote"):
        sig("remote_policy", "Careers page describes the team as remote-first",
            rng.randint(20, 90), careers, [])
    for type_, desc, days, countries in p.get("extra", []):
        sig(type_, desc, days, url(domain, "/press"), countries)

    funding = p.get("funding")
    return Company(
        id=next_id(), name=p["name"], domain=domain, website=url(domain),
        linkedin_company_url=FieldValue(
            value=f"https://linkedin.example/company/{slug(p['name'])}",
            source="company_website", source_url=url(domain),
            retrieved_at=ago(rng.randint(1, 10)), confidence=0.95),
        hq_country=p["hq"], hq_state=p.get("state"), office_countries=p["offices"],
        employee_count=p["emp"],
        industry=p["industry"], funding_stage=funding[0] if funding else None,
        last_funding_date=ago(funding[2]).date() if funding else None,
        open_roles_by_country=roles, detected_hr_stack=p["stack"],
        competitor_in_use=p.get("competitor"), signals=signals,
    )


def build_contacts(c: Company) -> list[Contact]:
    emp = c.employee_count or 0
    want = rng.randint(3, 4) if len(c.open_roles_by_country) > 1 else 2  # weak fits get 2
    picks = rng.sample(ROLES, k=want)
    if emp < 50:  # small companies: the founder is the buyer
        picks[0] = ("Founder/CEO", "Co-founder & CEO", "C-level")
    seen: set[str] = set()
    out: list[Contact] = []
    for persona, title, seniority in picks:
        if title in seen:
            continue
        seen.add(title)
        country = c.hq_country or "US"
        if rng.random() < 0.15 and len(c.office_countries) > 1:
            country = rng.choice(c.office_countries)
        firsts, lasts = NAMES.get(country, NAMES[c.hq_country or "US"])
        first, last = rng.choice(firsts), rng.choice(lasts)
        retrieved = ago(rng.randint(1, 30))

        email = None
        if rng.random() < 0.9:
            conf = round(rng.uniform(0.55, 0.98), 2)
            email = FieldValue(
                value=f"{slug(first)}.{slug(last)}@{c.domain}",
                source=rng.choice(["mock_apollo", "mock_hunter"]), retrieved_at=retrieved,
                confidence=conf, verified=conf >= 0.8, status="valid" if conf >= 0.8 else "risky",
                verification_method="provider_verified")
        phone = None
        if (num := fictional_phone(country)) and rng.random() < 0.75:
            phone = normalize_phone(FieldValue(
                value=num[0], label=num[1], source="mock_apollo", retrieved_at=retrieved,
                confidence=round(rng.uniform(0.6, 0.9), 2)), country)
        linkedin = None
        if rng.random() < 0.85:
            on_site = seniority in ("C-level", "VP") and rng.random() < 0.5
            linkedin = FieldValue(
                value=f"https://linkedin.example/in/{slug(first)}-{slug(last)}-"
                f"{rng.randint(100, 999)}",
                source="company_website" if on_site else "mock_pdl",
                source_url=url(c.domain, "/team") if on_site else None,
                retrieved_at=retrieved, confidence=round(rng.uniform(0.7, 0.95), 2))

        rule = region_rule(country)
        p = Contact(
            id=next_id(), company_id=c.id, full_name=f"{first} {last}", title=title,
            persona=persona, seniority=seniority,
            work_email=email, business_phone=phone, linkedin_url=linkedin,
            location_country=country, region_rule=rule, collected_at=retrieved)
        p.lawful_basis = lawful_basis(rule, field_sources(p))
        out.append(p)
    return out


def build_jobs(c: Company, n_contacts: int) -> list[EnrichmentJob]:
    jobs = []
    for i in range(rng.randint(1, 3)):
        start = ago(rng.randint(1, 40) + i * 7)
        jobs.append(EnrichmentJob(
            id=next_id(), company_id=c.id, domain=c.domain, status="done",
            stages={s: "done" for s in ("website", "ats_jobs", "news", "techstack",
                                         "providers", "verify", "score")},
            started_at=start, finished_at=start + timedelta(seconds=rng.randint(20, 90)),
            cost_usd=round(0.05 + n_contacts * rng.uniform(0.03, 0.12), 2)))
    return jobs


# --- Six weeks of the rep's work: every status, calls and emails, notes and AE handoffs -------
act = random.Random(7)  # its own stream, so the activity never moves the company draws

# Each account's story. Accounts not listed stay New (the five outside the US among them).
PLAN: dict[str, str] = {
    "Quillstack": "booked", "Tidewell Health": "booked", "Orchard Loop": "booked",
    "Pinecrest Robotics": "working", "Glasswing Bio": "working", "Marigold Studio": "working",
    "Fernhollow Commerce": "working", "Ironbark Security": "contacted",
    "Copperleaf Foods": "contacted", "Halcyon Learn": "contacted", "Driftwood Media": "contacted",
    "Saltmarsh Analytics": "contacted", "Redfern Legal": "contacted",
    "Stonegate Manufacturing": "nurture_lock_in", "Wrenfield Climate": "nurture",
    "Thistle & Pine Interiors": "dq_small", "Bramblewood Bakery Co": "dq_domestic",
}
# What happened with each person, in cadence order: (channel, outcome).
SCRIPTS: dict[str, list[tuple[str, str]]] = {
    "book_fast": [("call", "no_answer"), ("email", "sent"), ("call", "meeting_booked")],
    "book_reply": [("call", "voicemail"), ("email", "replied"), ("call", "meeting_booked")],
    "book_slow": [("call", "no_answer"), ("email", "sent"), ("call", "gatekeeper"),
                  ("linkedin", "sent"), ("email", "replied"), ("call", "meeting_booked")],
    "talked": [("call", "no_answer"), ("email", "sent"), ("call", "conversation")],
    "replied": [("call", "gatekeeper"), ("email", "replied")],
    "trying": [("call", "no_answer"), ("email", "sent")],
    "one": [("call", "voicemail")],
    "silent": [("call", "no_answer"), ("email", "sent"), ("call", "voicemail"),
               ("linkedin", "sent"), ("email", "sent")],
    "bounced": [("call", "gatekeeper"), ("email", "bounced")],
    "no": [("call", "not_interested")],
}
# Per story: one script per contact, best contact first, with how many days ago it started.
STORIES: dict[str, list[list[tuple[str, int]]]] = {
    "booked": [[("book_fast", 9), ("silent", 30)], [("book_reply", 16), ("trying", 4)],
               [("book_slow", 38), ("silent", 36), ("one", 0)]],
    "working": [[("talked", 7), ("trying", 3)], [("replied", 12), ("silent", 33)],
                [("talked", 5), ("one", 0)], [("replied", 20), ("bounced", 27)]],
    "contacted": [[("trying", 6), ("one", 0)], [("one", 1)], [("silent", 41)],
                  [("trying", 4), ("one", 2)], [("silent", 29), ("trying", 8)], [("one", 0)]],
    "nurture_lock_in": [[("talked", 24)]], "nurture": [[("talked", 18)]],
    "dq_small": [[("no", 14)]], "dq_domestic": [[("talked", 22)]],
}
STEP_DAY = [0, 2, 4, 7, 11]  # the cadence: days after the first touch
NOTES = {
    "no_answer": "", "voicemail": "Left a 20-second voicemail.", "gatekeeper":
    "Front desk took a message.", "conversation": "Real conversation, see notes.",
    "meeting_booked": "Booked a discovery call with the AE.", "not_interested":
    "Not a fit right now.", "sent": "", "replied": "Replied, open to a call.",
    "bounced": "Email bounced.",
}


def build_activity(companies: list[Company], contacts: list[Contact]) -> tuple[
        list[AccountState], list[dict[str, Any]], list[Touch]]:
    """Final account states, the status history that led there, and every touch."""
    people: dict[UUID, list[Contact]] = {}
    for p in contacts:
        people.setdefault(p.company_id, []).append(p)
    used: dict[str, int] = {}
    states, history, touches = [], [], []
    for c in companies:
        story = PLAN.get(c.name)
        if story is None:
            continue
        i = used[story] = used.get(story, -1) + 1
        mine: list[Touch] = []
        for p, (script, start) in zip(people[c.id], STORIES[story][i], strict=False):
            for step, (channel, outcome) in enumerate(SCRIPTS[script], start=1):
                day = STEP_DAY[step - 1] if step <= len(STEP_DAY) else STEP_DAY[-1] + step
                # a couple of hours before the anchor's noon UTC, never in the future
                at = ago(max(start - day, 0) + 0.02 + act.uniform(0, 0.12))
                mine.append(Touch(id=UUID(int=act.getrandbits(128), version=4),
                                  domain=c.domain, contact_id=p.id, channel=channel, step=step,
                                  outcome=outcome, note=NOTES[outcome], at=at))
        mine.sort(key=lambda t: t.at)
        touches += mine
        # the same moves log_touch and the AE handoff make, in time order
        status: AccountStatus = "New"
        changes: list[tuple[datetime, AccountStatus]] = []
        booked_with: Contact | None = None
        talked_at: datetime | None = None
        for t in mine:
            if status == "New":
                status = "Contacted"
                changes.append((t.at, status))
            if t.outcome in ("conversation", "replied") and status == "Contacted":
                status = "Working"
                changes.append((t.at, status))
            if t.outcome == "conversation":
                talked_at = t.at
            if t.outcome == "meeting_booked":
                booked_with = next(p for p in people[c.id] if p.id == t.contact_id)
                status = "Meeting booked"
                changes.append((t.at + timedelta(minutes=10), status))
        last = mine[-1].at
        state = AccountState(domain=c.domain, notes=research_notes(c), updated_at=last)
        if booked_with:
            state.handoff = handoff(c, booked_with, people[c.id])
        if story.startswith("nurture"):
            status = "Nurture"
            changes.append(((talked_at or last) + timedelta(hours=1), status))
            if story == "nurture_lock_in":
                state.red_flags = ["legacy_lock_in"]
                state.locked_vendor = c.detected_hr_stack[-1]
                state.contract_renewal_date = (ANCHOR + timedelta(days=240)).date()
        if story.startswith("dq"):
            status = "Disqualified"
            changes.append((last + timedelta(minutes=5), status))
            state.dq_reason = "too_small" if story == "dq_small" else "no_international_hiring"
            state.dq_note = ("18 people, all hiring in one office." if story == "dq_small" else
                             "Hires only in the US for the next year, said on the call.")
        state.status = status
        states.append(AccountState.model_validate(state.model_dump()))
        history += [{"domain": c.domain, "status": s, "at": at.isoformat()} for at, s in changes]
    return states, history, touches


def research_notes(c: Company) -> str:
    gap = sorted(set(c.open_roles_by_country) - set(c.office_countries) - {c.hq_country})
    lines = [f"{sum(c.open_roles_by_country.values())} open roles in "
             f"{len(c.open_roles_by_country)} countries."]
    if gap:
        lines.append(f"No entity in {country_list(gap)}: EOR fits there.")
    if c.competitor_in_use:
        lines.append(f"Uses {c.competitor_in_use} today: open with the battlecard question.")
    lines.append(f"HR stack: {', '.join(c.detected_hr_stack)}.")
    return " ".join(lines)


def handoff(c: Company, who: Contact, team: list[Contact]) -> Handoff:
    gap = sorted(set(c.open_roles_by_country) - set(c.office_countries) - {c.hq_country})
    return Handoff(
        pain=f"Wants to hire in {country_list(gap)} without opening entities.",
        impact="Offers in those countries wait weeks while they work out how to employ people.",
        current_process=f"{c.competitor_in_use} for some hires, contractors for the rest."
        if c.competitor_in_use else "Contractor agreements and manual international payments.",
        timeline="First hires in the new countries next quarter.",
        decision_process=f"{who.full_name} ({who.title}) owns it; finance signs the contract.",
        stakeholders=", ".join(f"{p.full_name} ({p.title})" for p in team if p is not who),
        next_step=(ANCHOR + timedelta(days=6)).date())


def main() -> None:
    companies, contacts, jobs = [], [], []
    for p in PROFILES:
        c = build_company(p)
        people = build_contacts(c)
        companies.append(c)
        contacts.extend(people)
        jobs.extend(build_jobs(c, len(people)))
    # A few contacts sit just inside the 90-day retention window, so the Compliance page has
    # something "expiring soon" to show. Set after generation so the random draws don't move.
    for i, p in enumerate(contacts[7::15]):
        when = ago(78 + i)
        p.collected_at = when
        for f in (p.work_email, p.business_phone, p.linkedin_url):
            if f:
                f.retrieved_at = when
    states, history, touches = build_activity(companies, contacts)
    doc = {
        "anchor": ANCHOR.isoformat(),
        "companies": [c.model_dump(mode="json", exclude={"countries_with_open_roles",
                                                         "employee_count_band"})
                      for c in companies],
        "contacts": [p.model_dump(mode="json") for p in contacts],
        "jobs": [j.model_dump(mode="json") for j in jobs],
        "states": [s.model_dump(mode="json") for s in states],
        "history": history,
        "touches": [t.model_dump(mode="json") for t in touches],
    }
    OUT.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {OUT}: {len(companies)} companies, {len(contacts)} contacts, {len(jobs)} jobs, "
          f"{len(states)} worked accounts, {len(touches)} touches")


if __name__ == "__main__":
    main()
