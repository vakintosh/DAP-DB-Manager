"""Tests for ddm import-stats (external runtime stats merge)."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path
from types import SimpleNamespace

from dap_db_manager.constants import FLAG_DIRTYNUM
from dap_db_manager.database.stats_importer import (
    apply_imported_stats,
    load_stats_json,
)
from dap_db_manager.utils import fat_to_mtime, mtime_to_fat


class _FakeEntry:
    def __init__(self, path: str, deleted: bool = False, **stats: int) -> None:
        self.path = path
        self._deleted = deleted
        self._data: dict[str, int] = {
            "playcount": 0,
            "rating": 0,
            "playtime": 0,
            "lastplayed": 0,
            "flag": 0,
            **stats,
        }

    def is_deleted(self) -> bool:
        return self._deleted

    def __getitem__(self, key: str) -> int:
        return self._data[key]

    def __setitem__(self, key: str, value: int) -> None:
        self._data[key] = value


def _fake_db(entries: list[_FakeEntry]) -> SimpleNamespace:
    return SimpleNamespace(index=SimpleNamespace(entries=entries))


def test_load_stats_json_converts_lastplayed_and_normalizes_nfc(tmp_path: Path) -> None:
    nfd_path = unicodedata.normalize(
        "NFD", "/<HDD0>/music/Classic/Sángo/North/01 She Yells.mp3"
    )
    unix_ts = 1797263287  # 2026-12-14
    stats_file = tmp_path / "stats.json"
    stats_file.write_text(
        json.dumps({nfd_path: {"playcount": 42, "lastplayed": unix_ts}}),
        encoding="utf-8",
    )

    loaded = load_stats_json(stats_file)
    nfc_key = unicodedata.normalize("NFC", nfd_path).lower()
    assert nfc_key in loaded
    assert loaded[nfc_key]["playcount"] == 42
    assert loaded[nfc_key]["lastplayed"] == mtime_to_fat(float(unix_ts))
    # Round-trip FAT timestamp stays within 2s (FAT32 has 2-second granularity)
    assert abs(fat_to_mtime(loaded[nfc_key]["lastplayed"]) - unix_ts) <= 2


def test_apply_imported_stats_merge_max_preserves_higher_ipod_stats() -> None:
    newer_fat = mtime_to_fat(1797263287.0)
    older_fat = mtime_to_fat(1790000000.0)

    e_keep = _FakeEntry(
        "/<HDD0>/music/Classic/A.mp3", playcount=100, lastplayed=newer_fat
    )
    e_upgrade = _FakeEntry(
        "/<HDD0>/music/Classic/B.mp3", playcount=5, lastplayed=older_fat
    )
    e_deleted = _FakeEntry("/<HDD0>/music/Classic/C.mp3", deleted=True, playcount=0)
    db = _fake_db([e_keep, e_upgrade, e_deleted])

    stats = {
        "/<hdd0>/music/classic/a.mp3": {"playcount": 30, "lastplayed": older_fat},
        "/<hdd0>/music/classic/b.mp3": {"playcount": 40, "lastplayed": newer_fat},
        "/<hdd0>/music/classic/missing.mp3": {"playcount": 10},
    }

    res = apply_imported_stats(db, stats, mode="max")
    assert res.total_db_entries == 2
    assert res.matched == 2
    assert res.updated == 1
    assert res.unchanged == 1
    assert res.unmatched_input == 1

    # Higher existing iPod values must NOT be lowered
    assert e_keep["playcount"] == 100
    assert e_keep["lastplayed"] == newer_fat
    assert e_keep["flag"] == 0

    # Lower existing values upgraded and flagged dirty
    assert e_upgrade["playcount"] == 40
    assert e_upgrade["lastplayed"] == newer_fat
    assert e_upgrade["flag"] & FLAG_DIRTYNUM


def test_apply_imported_stats_add_and_overwrite_modes() -> None:
    e = _FakeEntry("/<HDD0>/music/Classic/A.mp3", playcount=10, playtime=100)
    db = _fake_db([e])
    stats = {"/<hdd0>/music/classic/a.mp3": {"playcount": 5, "playtime": 50}}

    res_add = apply_imported_stats(db, stats, mode="add")
    assert res_add.updated == 1
    assert e["playcount"] == 15
    assert e["playtime"] == 150

    res_ow = apply_imported_stats(db, stats, mode="overwrite")
    assert res_ow.updated == 1
    assert e["playcount"] == 5
    assert e["playtime"] == 50
