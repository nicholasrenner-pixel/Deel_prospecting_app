"""Entity resolution: canonical company domains, and merging the same person across providers."""

from __future__ import annotations

import re
import unicodedata
from typing import Protocol

import tldextract
from rapidfuzz import fuzz

from deel_signal.core.models import FieldValue

# Bundled public-suffix snapshot only (no network fetch, no cache dir). The reserved RFC 2606
# TLDs count as suffixes so the fictional demo domains (acme.example) canonicalize like real ones.
_extract = tldextract.TLDExtract(
    cache_dir=None, suffix_list_urls=(), extra_suffixes=("example", "test")
)
DEMO_TLDS = (".example", ".test")
FUZZY_THRESHOLD = 90
CONTACT_FIELDS = ("work_email", "business_phone", "linkedin_url")


def canonical_domain(url_or_domain: str) -> str:
    """'https://www.Careers.Acme.co.uk/jobs' -> 'acme.co.uk'. Raises ValueError if no domain."""
    raw = url_or_domain.strip().lower()
    ext = _extract(raw if "://" in raw else f"http://{raw}")
    if not ext.domain or not ext.suffix:
        raise ValueError(f"not a domain: {url_or_domain!r}")
    return f"{ext.domain}.{ext.suffix}"


def is_demo_domain(domain: str) -> bool:
    """Fictional RFC 2606 domains: replayed from the demo dataset, served by mock providers."""
    return domain.endswith(DEMO_TLDS)


def person_key(name: str) -> str:
    """'Dr. María-José  O'Neil Jr.' -> 'maria jose oneil'. Drops titles, initials and suffixes."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z ]", "", re.sub(r"[-.]", " ", ascii_)).split()
    junk = {"dr", "mr", "mrs", "ms", "prof", "jr", "sr", "ii", "iii", "phd", "mba"}
    return " ".join(w for w in words if len(w) > 1 and w not in junk)


def same_person(a: str, b: str) -> bool:
    ka, kb = person_key(a), person_key(b)
    return bool(ka) and (ka == kb or fuzz.token_sort_ratio(ka, kb) >= FUZZY_THRESHOLD)


class HasContactFields(Protocol):
    full_name: str
    work_email: FieldValue | None
    business_phone: FieldValue | None
    linkedin_url: FieldValue | None
    field_history: dict[str, list[FieldValue]]


def merge_fields(target: HasContactFields, other: HasContactFields) -> None:
    """Per field, the most confident value wins (ties go to the newer one). The loser goes to
    target.field_history unless it is the same value."""
    for name in CONTACT_FIELDS:
        mine, theirs = getattr(target, name), getattr(other, name)
        history = target.field_history.setdefault(name, [])
        for old in other.field_history.get(name, []):
            if old not in history:
                history.append(old)
        if theirs is None:
            continue
        if mine is None or (theirs.confidence, theirs.retrieved_at) > (
                mine.confidence, mine.retrieved_at):
            setattr(target, name, theirs)
            loser = mine
        else:
            loser = theirs
        if loser is not None and loser.value != getattr(target, name).value and (
                loser not in history):
            history.append(loser)
        if not history:
            target.field_history.pop(name, None)
