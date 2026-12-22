from __future__ import annotations

import json
from pathlib import Path

from api.db import Database
from api.seed import seed_database


def test_seed_counts_and_idempotency(tmp_path: Path) -> None:
    db = Database(f"sqlite:///{(tmp_path / 'seed.db').as_posix()}")
    rc1, dc1 = seed_database(db)
    assert rc1 == 120
    assert dc1 == 3000

    # Running seed twice must not duplicate or fail.
    rc2, dc2 = seed_database(db)
    assert rc2 == 120
    assert dc2 == 3000


def test_no_dish_missing_allergen_data(temp_db: Database) -> None:
    with temp_db.transaction() as tx:
        rows = tx.fetchall("SELECT id, allergens_json, veg_type, jain_friendly FROM dishes")
    assert len(rows) == 3000
    for row in rows:
        parsed = json.loads(row["allergens_json"])
        assert isinstance(parsed, list), f"{row['id']} allergens is not a list"
        if row["veg_type"] == "egg":
            assert "egg" in parsed, f"{row['id']} is egg dish missing egg allergen"
        if row["jain_friendly"]:
            assert row["veg_type"] == "veg", f"{row['id']} is jain_friendly but not veg"


def test_closed_restaurants_flag_matches_dataset(temp_db: Database) -> None:
    with temp_db.transaction() as tx:
        closed = tx.fetchall("SELECT id FROM restaurants WHERE is_open = 0 ORDER BY id")
    assert [r["id"] for r in closed] == [
        "R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"
    ]
