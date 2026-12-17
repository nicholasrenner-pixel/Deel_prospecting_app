"""Compliance by design: region tags, lawful-basis records, suppression, retention and DSRs.

Enforced in code rather than left to the rep: a suppressed person is never looked up, stored
or drafted for; contact data past its TTL is deleted by a daily job; and one click exports or
erases everything held on a person.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal, get_args
from uuid import UUID

from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.dedupe import canonical_domain, person_key, same_person
from deel_signal.core.models import Contact, RegionRule, SuppressionEntry, utcnow

# EU member states plus the EEA (Iceland, Liechtenstein, Norway): GDPR applies.
GDPR_COUNTRIES = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT",
    "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "IS", "LI", "NO",
})

LEGITIMATE_INTEREST_NOTE = (
    "Legitimate interest (GDPR Art. 6(1)(f)): B2B outreach to a role-relevant business contact, "
    "using business contact data only. Opt-out honoured via the suppression list."
)

# What each tag means for the rep, shown on the Compliance page.
RULES: dict[RegionRule, str] = {
    "GDPR": "Legitimate-interest record kept. Every email says where we got their address and "
            "how to opt out.",
    "UK_GDPR": "As GDPR: legitimate-interest record, data source and opt-out in every email.",
    "CCPA": "US contacts default to CCPA. Business contact data only; honour opt-outs.",
    "CASL": "Canada: emails carry sender name, mailing address and an unsubscribe line.",
    "LGPD": "Brazil: business contact data only, with an opt-out in every email.",
    "other": "No specific regime detected. The same opt-out and suppression rules apply.",
}

SOURCE_NAMES = {"apollo": "Apollo", "hunter": "Hunter", "pdl": "People Data Labs",
                "company_website": "company website"}


def region_rule(country: str | None) -> RegionRule:
    """Map an ISO-3166 alpha-2 country to the privacy regime we tag the contact with.

    US maps to CCPA as the conservative default: we rarely know the contact's state.
    """
    match (country or "").upper():
        case c if c in GDPR_COUNTRIES:
            return "GDPR"
        case "GB":
            return "UK_GDPR"
        case "US":
            return "CCPA"
        case "CA":
            return "CASL"
        case "BR":
            return "LGPD"
        case _:
            return "other"


def source_label(source: str) -> str:
    """'mock_apollo' -> 'Apollo (mock)'."""
    base = source.removeprefix("mock_")
    name = SOURCE_NAMES.get(base, base.replace("_", " "))
    return f"{name} (mock)" if source.startswith("mock_") else name


def field_sources(c: Contact) -> list[str]:
    return sorted({source_label(f.source) for f in (c.work_email, c.business_phone,
                                                    c.linkedin_url, c.listed_on) if f})


def lawful_basis(rule: RegionRule, sources: list[str] | None = None) -> str | None:
    """The legitimate-interest record we store for EU/UK contacts, with the data's sources;
    None where no record is required."""
    if rule not in ("GDPR", "UK_GDPR"):
        return None
    return LEGITIMATE_INTEREST_NOTE + (f" Data from: {', '.join(sources)}." if sources else "")


# --- Suppression -------------------------------------------------------------------------------

SuppressionKind = Literal["email", "domain", "person"]
KINDS: tuple[SuppressionKind, ...] = get_args(SuppressionKind)
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def normalize(kind: str, value: str) -> str:
    """The canonical form we store and match on. Raises ValueError with a readable message.
    A person is written 'Full Name @ company-domain'."""
    v = value.strip()
    if kind == "email":
        if not EMAIL.fullmatch(v):
            raise ValueError(f"{v!r} isn't an email address.")
        return v.lower()
    if kind == "domain":
        domain = canonical_domain(v.rsplit("@", 1)[-1])
        if "." not in domain:
            raise ValueError(f"{v!r} isn't a domain.")
        return domain
    if kind == "person":
        name, sep, domain = v.rpartition("@")
        if not sep or not person_key(name) or "." not in domain:
            raise ValueError(f"{v!r}: write a person as 'Full Name @ company-domain'.")
        return f"{person_key(name)} @ {canonical_domain(domain)}"
    raise ValueError(f"Unknown kind {kind!r}: use email, domain or person.")


@dataclass(frozen=True)
class Suppression:
    """The suppression list, loaded once and checked many times."""

    emails: frozenset[str] = frozenset()
    domains: frozenset[str] = frozenset()
    people: frozenset[str] = frozenset()

    @classmethod
    def load(cls) -> Suppression:
        rows = db.list_suppression()
        return cls(*(frozenset(r.value for r in rows if r.kind == k) for k in KINDS))

    def reason(self, full_name: str, domain: str, email: str | None = None) -> str | None:
        """Why this person must not be contacted, or None."""
        email = (email or "").lower()
        if email and email in self.emails:
            return "Email is on the suppression list"
        if domain in self.domains or (email and canonical_domain(email.split("@")[-1])
                                      in self.domains):
            return "Domain is on the suppression list"
        if f"{person_key(full_name)} @ {domain}" in self.people:
            return "Person is on the suppression list"
        return None

    def blocks(self, c: Contact, domain: str) -> str | None:
        return self.reason(c.full_name, domain, c.work_email.value if c.work_email else None)


def add_suppression(kind: str, value: str, reason: str = "") -> bool:
    """Add one entry (normalized). False if it was already listed. Re-flags contacts."""
    added = db.add_suppression(kind, normalize(kind, value), reason)
    if added:
        db.audit("suppress", "compliance", f"Added a {kind} entry to the suppression list")
        apply_suppression()
    return added


def remove_suppression(ids: list[int]) -> None:
    db.delete_suppression(ids)
    db.audit("unsuppress", "compliance", f"Removed {len(ids)} suppression entries")
    apply_suppression()


def apply_suppression() -> int:
    """Set do_not_contact on every stored contact from the current list. Returns how many."""
    sup = Suppression.load()
    domains = {c.id: c.domain for c in db.list_companies()}
    flagged = 0
    for c in db.list_contacts():
        blocked = sup.blocks(c, domains.get(c.company_id, "")) is not None
        flagged += blocked
        if blocked != c.do_not_contact:
            c.do_not_contact = blocked
            db.save_contact(c)
    return flagged


CSV_FIELDS = ["kind", "value", "reason"]


def import_csv(text: str) -> tuple[int, list[str]]:
    """Rows of kind,value,reason (header required). Returns (added, problems)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    header = {(f or "").strip().lower() for f in reader.fieldnames or []}
    if not {"kind", "value"} <= header:
        return 0, ["The CSV needs a header row with kind,value (and optionally reason)."]
    added, problems = 0, []
    for n, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        kind = row.get("kind", "").lower()
        try:
            value = normalize(kind, row.get("value", ""))
        except ValueError as e:
            problems.append(f"Row {n}: {e}")
            continue
        added += db.add_suppression(kind, value, row.get("reason", ""))
    if added:
        db.audit("suppress", "compliance", f"Imported {added} suppression entries from CSV")
        apply_suppression()
    return added, problems


def export_csv(rows: list[SuppressionEntry] | None = None) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(CSV_FIELDS)
    for r in rows if rows is not None else db.list_suppression():
        w.writerow([r.kind, r.value, r.reason])
    return out.getvalue()


# --- Retention ---------------------------------------------------------------------------------

WARN_DAYS = 14  # the "expiring soon" window before the TTL


def last_collected(c: Contact) -> datetime:
    """When we last got this person's data: the newest current field, else when first stored."""
    dates = [f.retrieved_at for f in (c.work_email, c.business_phone, c.linkedin_url) if f]
    return max(dates) if dates else c.collected_at


@dataclass
class RetentionReport:
    ttl_days: int
    checked: int = 0
    deleted: int = 0
    history_pruned: int = 0
    expiring: list[Contact] = field(default_factory=list)

    def summary(self) -> str:
        return (f"TTL {self.ttl_days} days: checked {self.checked} contacts, deleted "
                f"{self.deleted}, pruned {self.history_pruned} older field values; "
                f"{len(self.expiring)} expire within {WARN_DAYS} days")


def erase_contact(contact_id: UUID) -> tuple[int, int]:
    """Delete a contact and everything derived from it. Returns (sequences, AI drafts). Their
    logged touches stay for the activity counts, without the person or the notes."""
    seq = int(db.get_sequence(contact_id) is not None)
    db.delete_sequence(contact_id)
    drafts = db.delete_ai_outputs(str(contact_id))
    db.anonymize_touches(contact_id)
    db.delete_contact_tasks(contact_id)
    db.delete_contact(contact_id)
    return seq, drafts


def retention_sweep(now: datetime | None = None, ttl_days: int | None = None
                    ) -> RetentionReport:
    """Delete contacts whose data is older than the TTL and drop expired older field values."""
    now = now or utcnow()
    report = RetentionReport(ttl_days or get_settings().retention_days)
    cutoff = now - timedelta(days=report.ttl_days)
    for c in db.list_contacts():
        report.checked += 1
        if last_collected(c) < cutoff:
            erase_contact(c.id)
            report.deleted += 1
            continue
        kept = {k: [f for f in v if f.retrieved_at >= cutoff] for k, v in c.field_history.items()}
        pruned = sum(map(len, c.field_history.values())) - sum(map(len, kept.values()))
        if pruned:
            c.field_history = {k: v for k, v in kept.items() if v}
            db.save_contact(c)
            report.history_pruned += pruned
        if last_collected(c) < cutoff + timedelta(days=WARN_DAYS):
            report.expiring.append(c)
    db.audit("retention", "compliance", report.summary())
    return report


# --- Data subject requests ---------------------------------------------------------------------


def find_subject(query: str) -> list[Contact]:
    """Everyone matching an email address (current or older value) or a name."""
    q = query.strip()
    if len(q) < 3:
        return []
    out = []
    for c in db.list_contacts():
        if "@" in q:
            emails = [c.work_email, *c.field_history.get("work_email", [])]
            hit = q.lower() in {f.value.lower() for f in emails if f}
        else:
            hit = same_person(c.full_name, q)
        if hit:
            out.append(c)
    return out


def _identifiers(contacts: list[Contact]) -> list[str]:
    """Names, emails and phones, current and older: what a cached page could contain."""
    ids = {c.full_name for c in contacts}
    for c in contacts:
        values = [c.work_email, c.business_phone, *c.field_history.get("work_email", []),
                  *c.field_history.get("business_phone", [])]
        ids |= {f.value for f in values if f}
    return sorted(ids)


def export_subject(contacts: list[Contact]) -> dict[str, Any]:
    """Everything held on the person, as one JSON-ready document (GDPR Art. 15)."""
    names = {c.id: c.name for c in db.list_companies()}
    keys = {x.lower() for x in _identifiers(contacts)}
    people = tuple(f"{person_key(c.full_name)} @ " for c in contacts)
    db.audit("dsr_export", "compliance", f"Exported the data held on {len(contacts)} contact "
             "record(s) for a data subject request")
    return {
        "generated_at": utcnow().isoformat(),
        "about": "Business contact data from licensed data providers and the company's own "
                 "website, held for B2B outreach on the basis recorded per contact.",
        "contacts": [{**c.model_dump(mode="json"), "company": names.get(c.company_id)}
                     for c in contacts],
        "sequences": [s.model_dump(mode="json") for c in contacts
                      if (s := db.get_sequence(c.id))],
        "ai_drafts": [d for c in contacts for d in db.list_ai_outputs(str(c.id))],
        "cached_web_pages_mentioning_them": db.count_cache_containing(sorted(keys)),
        "suppression_entries": [e.model_dump(mode="json") for e in db.list_suppression()
                                if e.value in keys or e.value.startswith(people)],
    }


def erase_subject(contacts: list[Contact], suppress: bool = True) -> str:
    """Delete everything held on the person (GDPR Art. 17). With suppress, keep only what is
    needed to never collect or contact them again: their email and name on the suppression list.
    The audit entry records counts, never the person's details."""
    domains = {c.id: c.domain for c in db.list_companies()}
    pages = db.delete_cache_containing(_identifiers(contacts))
    seqs = drafts = 0
    for c in contacts:
        s, d = erase_contact(c.id)
        seqs, drafts = seqs + s, drafts + d
        if suppress:
            if c.work_email:
                db.add_suppression("email", c.work_email.value.lower(), "Data subject request")
            if domain := domains.get(c.company_id):
                db.add_suppression("person", normalize("person", f"{c.full_name} @ {domain}"),
                                   "Data subject request")
    summary = (f"Erased {len(contacts)} contact record(s), {seqs} sequence(s), {drafts} AI "
               f"draft(s) and {pages} cached page(s); their call log kept as counts only, "
               "without the person or notes" + ("; added to the suppression list" if suppress
                                                else ""))
    db.audit("dsr_delete", "compliance", summary)
    return summary
