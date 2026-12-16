from collections.abc import Iterator
from pathlib import Path

import pytest

from deel_signal import seed
from deel_signal.core.config import get_settings


@pytest.fixture
def tmp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the app at an empty throwaway SQLite file."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    get_settings.cache_clear()
    yield db_path
    get_settings.cache_clear()


@pytest.fixture
def seeded_db(tmp_db: Path) -> Path:
    seed.main()
    return tmp_db
