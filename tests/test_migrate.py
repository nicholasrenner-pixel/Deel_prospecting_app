from pathlib import Path

from sqlmodel import select

from deel_signal.core import db, migrate
from deel_signal.core.models import MetaRow


def test_fresh_seed_has_every_migration_applied(seeded_db: Path) -> None:
    assert migrate.run() == []


def test_old_database_is_rescored_once(seeded_db: Path) -> None:
    c = db.list_companies()[0]
    db.save_company(c.model_copy(update={"total_score": 3.0, "temperature": "COLD"}))
    with db.session() as s:  # a database from before v2 has no migration rows
        for row in s.exec(select(MetaRow)):
            s.delete(row)
    assert migrate.run() == [name for name, _ in migrate.MIGRATIONS]
    rescored = db.get_company(c.id)
    assert rescored and rescored.total_score == c.total_score
    assert rescored.temperature == c.temperature
    assert any(a.action == "migrate" for a in db.list_audit())
    assert migrate.run() == []  # once only
    assert sum(a.action == "migrate" for a in db.list_audit()) == 1
