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
from deel_signal.core.models import Company, Contact, FieldValue
from deel_signal.core.scoring import country_name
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
    out = io.StringIO()
    if rows:
        w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return Export(fmt, out.getvalue(), len(rows), excluded)


def log_download(e: Export) -> None:
    left_out = ", ".join(f"{n} {why}" for why, n in e.excluded.items()) or "none"
    db.audit("export", f"export_{e.fmt}", f"{e.exported} contacts to {e.filename}; left out: "
             f"{left_out}")
