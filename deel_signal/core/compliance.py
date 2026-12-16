"""Privacy-region tagging and lawful-basis notes. Suppression, retention, DSR: Phase 6."""

from __future__ import annotations

from deel_signal.core.models import RegionRule

# EU member states plus the EEA (Iceland, Liechtenstein, Norway): GDPR applies.
GDPR_COUNTRIES = frozenset({
    "AT", "BE", "BG", "HR", "CY", "CZ", "DK", "EE", "FI", "FR", "DE", "GR", "HU", "IE", "IT",
    "LV", "LT", "LU", "MT", "NL", "PL", "PT", "RO", "SK", "SI", "ES", "SE", "IS", "LI", "NO",
})

LEGITIMATE_INTEREST_NOTE = (
    "Legitimate interest (GDPR Art. 6(1)(f)): B2B outreach to a role-relevant business contact, "
    "using business contact data only. Opt-out honoured via the suppression list."
)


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


def lawful_basis(rule: RegionRule) -> str | None:
    """The legitimate-interest record we store for EU/UK contacts; None where not required."""
    return LEGITIMATE_INTEREST_NOTE if rule in ("GDPR", "UK_GDPR") else None
