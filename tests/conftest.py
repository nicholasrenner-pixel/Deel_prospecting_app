from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest

from deel_signal import seed
from deel_signal.core import db
from deel_signal.core.config import get_settings
from deel_signal.core.http import Http
from deel_signal.core.models import Company


@pytest.fixture
def tmp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the app at an empty throwaway SQLite file."""
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("DB_PATH", str(db_path))
    monkeypatch.setenv("DEMO_STAGE_LATENCY", "0")
    monkeypatch.setenv("SCORING_OVERRIDE", str(tmp_path / "scoring.yaml"))
    monkeypatch.setenv("PROVIDERS_OVERRIDE", str(tmp_path / "providers.yaml"))
    monkeypatch.setenv("APP_OVERRIDE", str(tmp_path / "app.yaml"))
    monkeypatch.setenv("DEMO_MODE", "true")
    for key in ("APOLLO_API_KEY", "HUNTER_API_KEY", "PDL_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(key, "")  # a real key in .env must never reach a test
    monkeypatch.setenv("CRAWLER_CONTACT_EMAIL", "")  # tests opt in explicitly
    monkeypatch.setenv("ONLY_HQ_COUNTRY", "")  # every country; the market tests opt in
    get_settings.cache_clear()
    yield db_path
    get_settings.cache_clear()


@pytest.fixture
def seeded_db(tmp_db: Path) -> Path:
    seed.main()
    return tmp_db


@pytest.fixture
def new_account(seeded_db: Path) -> Company:
    """The best-scored sample account nobody has worked: status New, no touches, no tasks."""
    worked = db.list_states()
    return next(c for c in db.list_companies() if c.domain not in worked)


@pytest.fixture
async def http(tmp_db: Path) -> AsyncIterator[Http]:
    """No rate limit and no retry wait, so tests run instantly. respx intercepts every request."""
    client = Http("DeelSignalBot/test", 0, retry_wait=0)
    yield client
    await client.aclose()
