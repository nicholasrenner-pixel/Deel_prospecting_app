"""Small parsing helpers shared by the real adapters."""

from __future__ import annotations

from deel_signal.collectors.locations import parse_location


def country_code(text: str | None) -> str | None:
    """'United States' / 'united states' / 'US' -> 'US'; None when unknown or ambiguous."""
    codes = parse_location(text)
    return next(iter(codes)) if len(codes) == 1 else None


def linkedin_url(value: object) -> str | None:
    """Providers send 'linkedin.com/in/x', full URLs or bare handles; return a full URL."""
    if not isinstance(value, str) or not value.strip():
        return None
    v = value.strip()
    if v.startswith(("http://", "https://")):
        return v
    return f"https://{v}" if "linkedin." in v else f"https://www.linkedin.com/in/{v.strip('/')}"


def text(value: object) -> str | None:
    """Free plans send True/False instead of contact values: treat those as missing."""
    return (value.strip() or None) if isinstance(value, str) else None
