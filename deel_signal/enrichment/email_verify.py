"""Email verification: syntax, then an MX lookup, then the provider's own verdict.

Verdicts: valid (a provider confirmed the mailbox), risky (deliverable domain, mailbox not
confirmed: accept-all, unknown, or no provider check), invalid (bad syntax, no mail server, or a
provider said it bounces).
"""

from __future__ import annotations

import re

import dns.asyncresolver
import dns.exception
import dns.resolver

from deel_signal.core.models import FieldValue, VerifyStatus
from deel_signal.providers.base import EmailVerifier

SYNTAX = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
                    r"\.)+[A-Za-z]{2,}$")
RESERVED_TLDS = (".example", ".test", ".invalid", ".localhost")  # RFC 2606/6761: never in DNS
_mx_cache: dict[str, bool | None] = {}


def syntax_ok(email: str) -> bool:
    local = email.partition("@")[0]
    return bool(SYNTAX.match(email)) and len(email) <= 254 and len(local) <= 64 and (
        ".." not in email) and not local.startswith(".") and not local.endswith(".")


async def accepts_mail(domain: str) -> bool | None:
    """True if the domain has MX records (or an A record, the RFC 5321 fallback), False if it
    can't receive mail, None if unknown (reserved TLD, DNS timeout)."""
    domain = domain.lower()
    if domain.endswith(RESERVED_TLDS):
        return None
    if domain in _mx_cache:
        return _mx_cache[domain]
    result: bool | None
    try:
        await dns.asyncresolver.resolve(domain, "MX", lifetime=5)
        result = True
    except dns.resolver.NXDOMAIN:
        result = False
    except dns.resolver.NoAnswer:
        try:
            await dns.asyncresolver.resolve(domain, "A", lifetime=5)
            result = True
        except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN):
            result = False
        except dns.exception.DNSException:
            result = None
    except dns.exception.DNSException:
        result = None
    _mx_cache[domain] = result
    return result


async def verify_email(f: FieldValue, verifier: EmailVerifier | None = None) -> FieldValue:
    email = f.value.strip()
    status: VerifyStatus | None
    if not syntax_ok(email):
        status, method = "invalid", "syntax"
    elif (mx := await accepts_mail(email.rpartition("@")[2])) is False:
        status, method = "invalid", "mx_check"
    elif f.status is not None:
        status, method = f.status, "provider_verified"
    elif verifier is not None and (checked := await verifier.verify_email(email)):
        status, method = checked, "provider_verified"
    else:
        status, method = "risky", "mx_check" if mx else "unverified"
    return f.model_copy(update={"value": email, "status": status, "verified": status == "valid",
                                "verification_method": method})
