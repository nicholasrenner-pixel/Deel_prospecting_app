"""The seed: 20 US accounts and 5 elsewhere, every status, six weeks of touches. The sample
buttons add or remove only fictional accounts, never real ones."""

from collections import Counter
from datetime import timedelta
from pathlib import Path
from typing import get_args

from streamlit.testing.v1 import AppTest

from deel_signal import seed
from deel_signal.core import db, workflow
from deel_signal.core.cadence import WORKABLE
from deel_signal.core.models import AccountStatus, Company, Contact, Temperature, utcnow

APP = str(Path(__file__).parents[1] / "deel_signal" / "app" / "streamlit_app.py")


def test_seed_covers_every_status_and_temperature(seeded_db: Path) -> None:
    companies = db.list_companies()
    states = db.list_states()
    assert Counter(c.hq_country == "US" for c in companies) == {True: 20, False: 5}
    assert {s.status for s in states.values()} | {"New"} == set(get_args(AccountStatus))
    assert {c.temperature for c in companies} == set(get_args(Temperature))
    per = Counter(p.company_id for p in db.list_contacts())
    assert set(per.values()) <= {2, 3, 4}
    for s in states.values():
        if s.status == "Meeting booked":
            assert not s.handoff.missing()
        assert s.notes
    touches = db.list_touches()
    assert min(t.at for t in touches) < utcnow() - timedelta(days=35)
    assert max(t.at for t in touches) <= utcnow()
    # history ends where the state is, and no workable account has a stale cadence
    for domain, s in states.items():
        assert db.list_status_changes(domain)[-1].to_status == s.status
    open_steps = [t for t in db.list_tasks() if t.kind == "cadence_step"]
    assert open_steps and all(states[t.domain].status in WORKABLE for t in open_steps)


def real_account() -> Company:
    c = Company(name="Kept Co", domain="kept.invalid", website="https://kept.invalid")
    db.save_company(c)
    db.save_contact(Contact(company_id=c.id, full_name="Pat Kept", title="VP People",
                            persona="CHRO/VP People", seniority="VP"))
    workflow.save_notes(c.domain, "Real research")
    return c


def test_delete_then_restore_never_touches_real_accounts(seeded_db: Path) -> None:
    kept = real_account()
    assert seed.delete_samples() == 25
    assert [c.domain for c in db.list_companies()] == ["kept.invalid"]
    assert [p.full_name for p in db.list_contacts()] == ["Pat Kept"]
    assert set(db.list_states()) == {"kept.invalid"}
    assert not db.list_touches() and not db.list_tasks()
    assert seed.restore_samples() == 25
    assert len(db.list_companies()) == 26 and db.get_state(kept.domain).notes == "Real research"
    assert db.get_company(kept.id) is not None
    assert seed.restore_samples() == 0  # nothing missing, nothing duplicated
    assert len(db.list_contacts()) == 1 + len(seed.load_seed(
        Path(seed.get_settings().seed_path), utcnow()).contacts)


def test_restore_gives_fresh_ids_when_an_old_copy_holds_them(seeded_db: Path) -> None:
    """A database with an older copy of a sample account: its rows keep their ids and data."""
    old = db.list_companies()[0]
    old_people = {p.id: p.full_name for p in db.list_contacts(old.id)}
    keep = {old.domain}
    db.delete_domains({c.domain for c in db.list_companies()} - keep)
    sample = seed.load_seed(Path(seed.get_settings().seed_path), utcnow())
    taken = next(p for p in sample.contacts if p.company_id != old.id)
    db.save_contact(Contact(id=taken.id, company_id=old.id, full_name="Old Copy", title="CFO",
                            persona="CFO/Finance", seniority="C-level"))
    seed.restore_samples()
    assert {p.id: p.full_name for p in db.list_contacts(old.id)} == {**old_people,
                                                                     taken.id: "Old Copy"}
    assert any(p.full_name == taken.full_name and p.id != taken.id for p in db.list_contacts())
    assert len(db.list_companies()) == 25


def test_sample_buttons_on_the_providers_page(seeded_db: Path) -> None:
    real_account()
    at = AppTest.from_file(APP, default_timeout=60)
    at.switch_page("app_pages/providers.py")
    at.run()
    assert not at.exception
    assert any("25 fictional accounts loaded" in c.value for c in at.caption)
    at.button(key="delete_samples").click().run()
    assert not at.exception
    assert [c.domain for c in db.list_companies()] == ["kept.invalid"]
    at.button(key="restore_samples").click().run()
    assert len(db.list_companies()) == 26
