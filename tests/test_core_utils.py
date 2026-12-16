import pytest

from deel_signal.core.compliance import lawful_basis, region_rule
from deel_signal.core.dedupe import canonical_domain


@pytest.mark.parametrize(("country", "rule"), [
    ("DE", "GDPR"), ("no", "GDPR"), ("GB", "UK_GDPR"), ("US", "CCPA"), ("CA", "CASL"),
    ("BR", "LGPD"), ("SG", "other"), ("CH", "other"), (None, "other"),
])
def test_region_rule(country: str | None, rule: str) -> None:
    assert region_rule(country) == rule


def test_lawful_basis_only_for_eu_uk() -> None:
    assert lawful_basis("GDPR") and lawful_basis("UK_GDPR")
    assert lawful_basis("CCPA") is None


@pytest.mark.parametrize(("raw", "domain"), [
    ("https://www.Careers.Acme.co.uk/jobs", "acme.co.uk"),
    ("acme.com", "acme.com"),
    ("jobs.lever.co", "lever.co"),
    ("lumorapay.example", "lumorapay.example"),
    ("  HTTP://Sub.Lumorapay.Example/team ", "lumorapay.example"),
])
def test_canonical_domain(raw: str, domain: str) -> None:
    assert canonical_domain(raw) == domain


@pytest.mark.parametrize("bad", ["localhost", "not a domain", ""])
def test_canonical_domain_rejects_non_domains(bad: str) -> None:
    with pytest.raises(ValueError):
        canonical_domain(bad)
