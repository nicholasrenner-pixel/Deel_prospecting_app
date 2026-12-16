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
from deel_signal.core.models import Company, Contact, EnrichmentJob, FieldValue, Signal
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
    dict(name="Orchard Loop", industry="E-commerce", hq="NL", emp=290, offices=["NL"],
         roles={"NL": 4, "DE": 3, "ES": 3, "PT": 2, "GR": 2, "RO": 2},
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
    dict(name="Fernhollow Commerce", industry="E-commerce", hq="GB", emp=1500,
         offices=["GB", "IE", "DE"], roles={"GB": 10, "DE": 3, "IE": 2, "PL": 4},
         stack=["Workday", "Greenhouse"]),
    dict(name="Saltmarsh Analytics", industry="SaaS", hq="DE", emp=95, offices=["DE"],
         roles={"DE": 3, "AT": 1}, funding=("Series A", "$12M", 150),
         stack=["Personio", "Workable"], remote=True),
    dict(name="Pinecrest Robotics", state="PA", industry="Robotics", hq="US", emp=430,
         offices=["US", "DE", "JP"], roles={"US": 8, "DE": 2, "JP": 2, "KR": 1},
         funding=("Series B", "$55M", 200), competitor="G-P", stack=["Lever", "ADP", "G-P"]),
    dict(name="Halcyon Learn", industry="Edtech", hq="AU", emp=260, offices=["AU"],
         roles={"AU": 5, "NZ": 2, "PH": 3, "IN": 2}, stack=["Workable", "Employment Hero"],
         remote=True, contractor=True),
    dict(name="Marigold Studio", industry="SaaS", hq="IL", emp=180, offices=["IL"],
         roles={"IL": 6, "US": 2, "PL": 2}, funding=("Series A", "$20M", 130),
         stack=["Greenhouse", "HiBob"], hr=(40, "Posted a Head of People role")),
    dict(name="Ironbark Security", state="VA", industry="Cybersecurity", hq="US", emp=2600,
         offices=["US", "GB", "IN", "IL"], roles={"US": 30, "GB": 5, "IN": 12, "IL": 4, "PL": 3},
         funding=("Series E", "$200M", 80), stack=["Workday", "Greenhouse"]),
    dict(name="Copperleaf Foods", state="OR",
         industry="E-commerce", hq="US", emp=75, offices=["US"],
         roles={"US": 3, "CA": 1, "MX": 1}, funding=("Seed", "$6M", 60), stack=["Gusto"]),
    dict(name="Glasswing Bio", industry="Biotech", hq="CH", emp=300, offices=["CH", "DE"],
         roles={"CH": 5, "DE": 2, "GB": 2, "US": 2}, funding=("Series B", "$90M", 45),
         stack=["Workday", "Lever"]),
    dict(name="Driftwood Media", industry="Media", hq="ES", emp=120, offices=["ES"],
         roles={"ES": 3, "PT": 2, "MX": 2, "AR": 1}, stack=["Workable", "Factorial"],
         remote=True, contractor=True),
    dict(name="Wrenfield Climate", industry="Climate tech", hq="DK", emp=38, offices=["DK"],
         roles={"DK": 2, "DE": 1, "NL": 1}, funding=("Seed", "$4M", 25),
         stack=["Workable"], remote=True, contractor=True),
    # --- weak fit: makes the ranking mean something
    dict(name="Stonegate Manufacturing", state="OH", industry="Manufacturing", hq="US", emp=2900,
         offices=["US"], roles={"US": 12}, stack=["ADP", "Workday"]),
    dict(name="Bramblewood Bakery Co", industry="Food & beverage", hq="GB", emp=30,
         offices=["GB"], roles={"GB": 2}, stack=["BrightHR"]),
    dict(name="Redfern Legal", industry="Legal services", hq="AU", emp=45, offices=["AU"],
         roles={"AU": 1}, stack=["Employment Hero"]),
    dict(name="Larkspur Dental Group", state="TX", industry="Healthcare services", hq="US", emp=900,
         offices=["US"], roles={"US": 20}, stack=["ADP"]),
    dict(name="Ashgrove Property", industry="Real estate", hq="CA", emp=60, offices=["CA"],
         roles={"CA": 2}, stack=["Ceridian Dayforce"]),
    dict(name="Moonrise Hostels", industry="Hospitality", hq="PT", emp=140,
         offices=["PT", "ES"], roles={"PT": 3, "ES": 2}, stack=["Factorial"]),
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
    want = rng.randint(3, 6) if len(c.open_roles_by_country) > 1 else 3  # weak fits get 3
    picks = rng.sample(ROLES[:10], k=want - 1) + [rng.choice(ROLES)]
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
    for i, p in enumerate(contacts[7::20]):
        when = ago(78 + i)
        p.collected_at = when
        for f in (p.work_email, p.business_phone, p.linkedin_url):
            if f:
                f.retrieved_at = when
    doc = {
        "anchor": ANCHOR.isoformat(),
        "companies": [c.model_dump(mode="json", exclude={"countries_with_open_roles",
                                                         "employee_count_band"})
                      for c in companies],
        "contacts": [p.model_dump(mode="json") for p in contacts],
        "jobs": [j.model_dump(mode="json") for j in jobs],
    }
    OUT.write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {OUT}: {len(companies)} companies, {len(contacts)} contacts, {len(jobs)} jobs")


if __name__ == "__main__":
    main()
