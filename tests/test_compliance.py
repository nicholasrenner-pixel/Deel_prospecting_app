"""Phase 6: suppression, retention, data subject requests and the Compliance page."""

from datetime import timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from deel_signal.core import compliance as cp
from deel_signal.core import db
from deel_signal.core.models import AiOutputRow, Contact, HttpCacheRow, Sequence, utcnow
from deel_signal.enrichment.pipeline import discover

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def lumora_people() -> tuple[str, list[Contact]]:
    c = db.get_company_by_domain("lumorapay.example")
    assert c
    return c.domain, sorted(db.list_contacts(c.id), key=lambda p: p.full_name)


@pytest.mark.parametrize(("kind", "value", "expected"), [
    ("email", " Jane@Acme.COM ", "jane@acme.com"),
    ("domain", "https://www.acme.com/about", "acme.com"),
    ("domain", "jane@sales.acme.co.uk", "acme.co.uk"),
    ("person", "Dr. Jane  O'Neil @ www.acme.com", "jane oneil @ acme.com"),
])
def test_normalize(kind: str, value: str, expected: str) -> None:
    assert cp.normalize(kind, value) == expected


@pytest.mark.parametrize(("kind", "value"), [
    ("email", "not-an-email"), ("domain", "localhost"), ("person", "Jane Doe"), ("phone", "1"),
])
def test_normalize_rejects(kind: str, value: str) -> None:
    with pytest.raises(ValueError):
        cp.normalize(kind, value)


def test_suppression_csv_round_trip_and_flags_contacts(seeded_db: Path) -> None:
    domain, people = lumora_people()
    p = next(x for x in people if x.work_email)
    other = next(x for x in people if x is not p)
    assert p.work_email
    text = (f"kind,value,reason\nemail,{p.work_email.value.upper()},asked\nphone,123,\n"
            f"person,{other.full_name} @ {domain},left the company\n")
    added, problems = cp.import_csv(text)
    assert added == 2 and len(problems) == 1 and "Row 3" in problems[0]
    assert cp.import_csv(text)[0] == 0  # nothing new the second time
    flagged = {c.full_name for c in db.list_contacts() if c.do_not_contact}
    assert flagged == {p.full_name, other.full_name}
    assert "email," + p.work_email.value.lower() in cp.export_csv()
    assert cp.import_csv("value\nx@y.com\n")[1]  # a header without kind is refused

    cp.remove_suppression([e.id for e in db.list_suppression() if e.id])
    assert not any(c.do_not_contact for c in db.list_contacts())


async def test_suppressed_domain_is_never_looked_up(seeded_db: Path) -> None:
    domain, people = lumora_people()
    for p in people:
        cp.erase_contact(p.id)
    cp.add_suppression("domain", domain)
    await discover([domain])
    job = max((j for j in db.list_jobs() if j.domain == domain), key=lambda j: j.started_at)
    assert job.stages["providers"] == "skipped: domain is on the suppression list"
    assert job.cost_usd == 0 and not db.list_contacts(people[0].company_id)


async def test_suppressed_person_is_not_stored_again(seeded_db: Path) -> None:
    domain, people = lumora_people()
    gone = people[0]
    cp.erase_subject([gone], suppress=True)
    await discover([domain])  # the mock providers return the same people again
    _, after = lumora_people()
    assert gone.full_name not in {p.full_name for p in after}
    assert len(after) == len(people) - 1


def test_retention_deletes_old_data_and_prunes_history(seeded_db: Path) -> None:
    domain, people = lumora_people()
    old, keep = people[0], people[1]
    long_ago = utcnow() - timedelta(days=200)
    for f in (old.work_email, old.business_phone, old.linkedin_url):
        if f:
            f.retrieved_at = long_ago
    old.collected_at = long_ago
    db.save_contact(old)
    db.save_sequence(Sequence(contact_id=old.id, email_subject="s", email_body="b",
                              call_opener="o", voicemail="v", linkedin_note="n"))
    db.save_ai_output("k-old", "sequence", str(old.id), {"x": 1})
    assert keep.work_email
    stale = keep.work_email.model_copy(update={"value": "old@lumorapay.example",
                                               "retrieved_at": long_ago})
    keep.field_history = {"work_email": [stale]}
    db.save_contact(keep)

    report = cp.retention_sweep()
    assert report.deleted == 1 and report.history_pruned == 1
    ids = {c.id for c in db.list_contacts()}
    assert old.id not in ids and keep.id in ids
    assert db.get_sequence(old.id) is None and db.list_ai_outputs(str(old.id)) == []
    assert any(a.action == "retention" for a in db.list_audit())


def test_seed_has_contacts_expiring_soon(seeded_db: Path) -> None:
    report = cp.retention_sweep()
    assert report.deleted == 0 and len(report.expiring) == 5


def test_lawful_basis_records_the_source(seeded_db: Path) -> None:
    eu = [c for c in db.list_contacts() if c.region_rule in ("GDPR", "UK_GDPR")]
    assert eu and all(c.lawful_basis and "Data from:" in c.lawful_basis for c in eu if
                      c.work_email or c.business_phone or c.linkedin_url)
    assert all(c.lawful_basis is None for c in db.list_contacts()
               if c.region_rule not in ("GDPR", "UK_GDPR"))


def test_dsr_export_and_erase_everything(seeded_db: Path) -> None:
    _, people = lumora_people()
    p = next(x for x in people if x.work_email)
    assert p.work_email
    email = p.work_email.value
    db.save_sequence(Sequence(contact_id=p.id, email_subject="s", email_body="b",
                              call_opener="o", voicemail="v", linkedin_note="n"))
    db.save_ai_output("k1", "sequence", str(p.id), {"x": 1})
    with db.session() as s:
        s.add(HttpCacheRow(url="https://lumorapay.example/team", fetched_ts=0, status=200,
                           body=f"<p>{p.full_name}, {p.title}</p>"))
        s.add(HttpCacheRow(url="https://lumorapay.example/", fetched_ts=0, status=200,
                           body="<p>Welcome</p>"))

    assert cp.find_subject(email.upper()) == [p]
    assert p in cp.find_subject(p.full_name.lower())
    assert cp.find_subject("ab") == []
    doc = cp.export_subject([p])
    assert doc["contacts"][0]["full_name"] == p.full_name and doc["sequences"]
    assert doc["ai_drafts"] == [{"x": 1}] and doc["cached_web_pages_mentioning_them"] == 1

    summary = cp.erase_subject([p], suppress=True)
    assert "1 sequence(s), 1 AI draft(s) and 1 cached page(s)" in summary
    assert cp.find_subject(email) == []
    with db.session() as s:
        assert s.get(HttpCacheRow, "https://lumorapay.example/team") is None
        assert s.get(HttpCacheRow, "https://lumorapay.example/") is not None
        assert s.get(AiOutputRow, "k1") is None
    assert {e.kind for e in db.list_suppression()} == {"email", "person"}
    trail = " ".join(a.detail for a in db.list_audit())
    assert email not in trail and p.full_name not in trail  # the audit keeps counts only


def test_sequences_page_refuses_suppressed_contact(seeded_db: Path) -> None:
    domain, people = lumora_people()
    cp.add_suppression("domain", domain)
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/sequences.py")
    at.query_params["company"] = domain
    at.run()
    assert not at.exception
    assert any("do not contact" in w.value for w in at.warning) and not at.code


def test_compliance_page_suppress_and_erase(seeded_db: Path) -> None:
    _, people = lumora_people()
    p = next(x for x in people if x.work_email)
    assert p.work_email
    at = AppTest.from_file(APP, default_timeout=30)
    at.switch_page("app_pages/compliance.py").run()
    assert not at.exception
    assert [t.label for t in at.tabs][0].endswith("Region rules")

    at.text_input(key="dsr_query").set_value(p.work_email.value).run()
    assert any("Name" in df.value and df.value["Name"].tolist() == [p.full_name]
               for df in at.dataframe)
    next(c for c in at.checkbox if c.label.startswith("I want to delete")).check().run()
    next(b for b in at.button if b.label == "Delete everything").click().run()
    assert not at.exception
    assert any("Erased 1 contact record(s)" in s.value for s in at.success)
    assert cp.find_subject(p.work_email.value) == []
    assert any(e.kind == "email" for e in db.list_suppression())
