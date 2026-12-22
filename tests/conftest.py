from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.db import Database, reset_default_db
from api.seed import seed_database


class FakeClock:
    """Deterministic injectable UTC clock for rule and order tests."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 12, 22, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self._now

    def advance(self, **kwargs: float) -> datetime:
        self._now = self._now + timedelta(**kwargs)
        return self._now


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def temp_db(tmp_path: Path) -> Database:
    db_path = tmp_path / "test_twiggy.db"
    db = Database(f"sqlite:///{db_path.as_posix()}")
    seed_database(db)
    old_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = db.database_url
    reset_default_db(db)
    yield db
    reset_default_db(None)
    if old_url is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old_url
