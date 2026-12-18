"""Contact exports (plain CSV, HubSpot, Salesforce). The suppression list is checked first,
every time, and each download is written to the audit log."""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from uuid import UUID

from deel_signal.core import db
from deel_signal.core.compliance import Suppression, field_sources
from deel_signal.core.facts import product
from deel_signal.core.models import AccountState, Company, Contact, FieldValue
from deel_signal.core.scoring import country_name, why_now
from deel_signal.exports.crm_schema import FORMATS


@dataclass
class Export:
    fmt: str
    text: str
    exported: int
    excluded: Counter[str] = field(default_factory=Counter)

    @property
    def filename(self) -> str:
        return f"deel_signal_contacts_{self.fmt}.csv"

    @property
    def data(self) -> bytes:
        """UTF-8 with a BOM, so Excel shows accents and non-Latin names correctly."""
        return BOM + self.text.encode("utf-8")


BOM = b"\xef\xbb\xbf"
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def safe(value: str) -> str:
    """Stop spreadsheet formula injection (OWASP): a cell starting with = + - @ is text."""
    return "'" + value if value.startswith(FORMULA_START) else value


def to_csv(rows: list[dict[str, str]]) -> str:
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows({k: safe(v) for k, v in r.items()} for r in rows)
    return out.getvalue()


def accounts_csv(companies: list[Company], states: dict[str, AccountState]) -> str:
    """One row per account: score, temperature, status, route and why now."""
    return to_csv([{
        "company": c.name, "domain": c.domain, "website": str(c.website),
        "hq_country": c.hq_country or "", "hq_state": c.hq_state or "",
        "employees": str(c.employee_count or ""), "industry": c.industry or "",
        "score": f"{c.total_score:.0f}", "temperature": c.temperature,
        "status": states[c.domain].status if c.domain in states else "New",
        "lead_product": product(c.primary_product).name if c.primary_product else "",
        "competitor": c.competitor_in_use or "", "why_now": why_now(c, 3),
    } for c in companies])


def _value(f: FieldValue | None) -> str:
    return f.value if f and f.status != "invalid" else ""  # never export a failed address


def record(c: Contact, company: Company) -> dict[str, str]:
    first, _, last = c.full_name.partition(" ")
    return {
        "first_name": first, "last_name": last or first, "full_name": c.full_name,
        "title": c.title, "persona": c.persona, "seniority": c.seniority,
        "company": company.name, "website": str(company.website), "domain": company.domain,
        "country": country_name(c.location_country) if c.location_country else "",
        "work_email": _value(c.work_email),
        "work_email_status": (c.work_email.status or "unchecked") if c.work_email else "",
        "work_email_source": c.work_email.source if c.work_email else "",
        "business_phone": _value(c.business_phone),
        "phone_line_type": (c.business_phone.label or "") if c.business_phone else "",
        "phone_source": c.business_phone.source if c.business_phone else "",
        "linkedin_url": c.linkedin_url.value if c.linkedin_url else "",
        "linkedin_source": c.linkedin_url.source if c.linkedin_url else "",
        "contact_score": f"{c.contact_score:.0f}", "account_score": f"{company.total_score:.0f}",
        "region_rule": c.region_rule, "lawful_basis": c.lawful_basis or "",
        "sources": ", ".join(field_sources(c)), "lead_source": "Deel Signal",
    }


def build(contacts: list[Contact], companies: dict[UUID, Company], fmt: str) -> Export:
    """The export file. Suppressed and do-not-contact people are left out and counted."""
    mapping = FORMATS[fmt]
    sup = Suppression.load()
    rows, excluded = [], Counter[str]()
    for c in contacts:
        company = companies.get(c.company_id)
        if company is None:
            continue
        if c.do_not_contact or sup.blocks(c, company.domain):
            excluded["on the suppression list"] += 1
            continue
        rec = record(c, company)
        rows.append({f.column: rec[f.key] for f in mapping} if mapping else rec)
    return Export(fmt, to_csv(rows), len(rows), excluded)


def log_download(e: Export) -> None:
    left_out = ", ".join(f"{n} {why}" for why, n in e.excluded.items()) or "none"
    db.audit("export", f"export_{e.fmt}", f"{e.exported} contacts to {e.filename}; left out: "
             f"{left_out}")
