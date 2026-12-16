"""Phone numbers: parsed with `phonenumbers`, stored as E.164, checked against the contact's
country. The provider's line-type label (direct_dial / office / mobile) is kept as given."""

from __future__ import annotations

import phonenumbers

from deel_signal.core.models import FieldValue, VerifyStatus


def normalize_phone(f: FieldValue, country: str | None) -> FieldValue:
    """valid: a real number in the contact's country. risky: a possible number in an unassigned
    range (fictional demo ranges land here) or in another country. invalid: not a phone number."""
    try:
        n = phonenumbers.parse(f.value, (country or "").upper() or None)
    except phonenumbers.NumberParseException:
        return f.model_copy(update={"status": "invalid", "verified": False,
                                    "verification_method": "e164"})
    if not phonenumbers.is_possible_number(n):
        return f.model_copy(update={"status": "invalid", "verified": False,
                                    "verification_method": "e164"})
    e164 = phonenumbers.format_number(n, phonenumbers.PhoneNumberFormat.E164)
    region = phonenumbers.region_code_for_number(n)
    status: VerifyStatus = "valid"
    method = "e164_country_match"
    confidence = f.confidence
    if not phonenumbers.is_valid_number(n):
        status, method = "risky", "e164_unassigned_range"
    elif country and region != country.upper():
        status, method, confidence = "risky", f"e164_country_mismatch_{region}", confidence * 0.7
    return f.model_copy(update={"value": e164, "status": status, "verified": status == "valid",
                                "verification_method": method,
                                "confidence": round(confidence, 2)})
