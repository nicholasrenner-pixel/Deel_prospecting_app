"""Data migrations: one-off changes to stored data, each run once per database.

New tables and new model fields need none (tables are created on connect, and fields live in
JSON documents with defaults). This is for transforms, such as re-scoring every account after
the scoring formula changes.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlmodel import select

from deel_signal.core import db
from deel_signal.core.models import MetaRow
from deel_signal.core.scoring import rescore_all

PREFIX = "migration:"
MIGRATIONS: list[tuple[str, Callable[[], object]]] = [
    # v2 normalizes the score to 0-100 and adds temperatures to every account.
    ("2026-12-17-v2-score-normalization", rescore_all),
]


def applied() -> set[str]:
    with db.session() as s:
        return {r.key.removeprefix(PREFIX) for r in s.exec(select(MetaRow))
                if r.key.startswith(PREFIX)}


def mark_applied(names: list[str]) -> None:
    with db.session() as s:
        for name in names:
            s.merge(MetaRow(key=PREFIX + name))


def run() -> list[str]:
    """Apply every migration this database hasn't had yet, in order. Returns their names."""
    done = applied()
    ran = []
    for name, fn in MIGRATIONS:
        if name not in done:
            fn()
            mark_applied([name])
            db.audit("migrate", "deel_signal", name)
            ran.append(name)
    return ran


def mark_all_applied() -> None:
    """A freshly seeded database is already in the latest shape."""
    mark_applied([name for name, _ in MIGRATIONS])
