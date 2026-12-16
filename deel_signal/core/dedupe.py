"""Entity resolution keys. Contact merging (rapidfuzz) arrives in Phase 4."""

from __future__ import annotations

import tldextract

# Bundled public-suffix snapshot only (no network fetch, no cache dir). The reserved RFC 2606
# TLDs count as suffixes so the fictional demo domains (acme.example) canonicalize like real ones.
_extract = tldextract.TLDExtract(
    cache_dir=None, suffix_list_urls=(), extra_suffixes=("example", "test")
)


def canonical_domain(url_or_domain: str) -> str:
    """'https://www.Careers.Acme.co.uk/jobs' -> 'acme.co.uk'. Raises ValueError if no domain."""
    raw = url_or_domain.strip().lower()
    ext = _extract(raw if "://" in raw else f"http://{raw}")
    if not ext.domain or not ext.suffix:
        raise ValueError(f"not a domain: {url_or_domain!r}")
    return f"{ext.domain}.{ext.suffix}"
