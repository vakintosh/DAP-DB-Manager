"""Import external runtime statistics (playcount, lastplayed, rating, playtime) into a Rockbox database.

Supports three merge modes:
- ``max`` (default): keeps ``max(existing, imported)`` per field so existing iPod
  listening history is never overwritten and repeated runs are idempotent.
- ``add``: adds imported ``playcount``/``playtime`` to existing values and takes
  ``max`` for ``lastplayed``/``rating``.
- ``overwrite``: replaces existing values with imported values when present.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..constants import FLAG_DIRTYNUM
from ..utils import mtime_to_fat

MergeMode = Literal["max", "add", "overwrite"]

IMPORTABLE_TAGS = ("playcount", "rating", "playtime", "lastplayed")


@dataclass(slots=True)
class ImportStatsResult:
    """Summary of an ``import-stats`` run."""

    total_db_entries: int = 0
    total_input_records: int = 0
    matched: int = 0
    updated: int = 0
    unchanged: int = 0
    unmatched_input: int = 0


def _norm_key(path: str) -> str:
    """Normalize a DAP path to NFC lowercase for case-insensitive matching."""
    return unicodedata.normalize("NFC", path).strip().lower()


def _to_rockbox_value(tag: str, raw_value: Any) -> int:
    """Convert an input JSON value into the integer Rockbox stores in database_idx.tcd."""
    val = int(round(float(raw_value)))
    if val <= 0:
        return 0
    if tag == "lastplayed":
        # Input JSON uses Unix epoch seconds; Rockbox tag_lastplayed stores FAT32 packed datetime.
        return mtime_to_fat(float(val))
    return val


def _merge_value(tag: str, existing: int, imported: int, mode: MergeMode) -> int:
    if imported <= 0:
        return existing
    if mode == "overwrite":
        return imported
    if mode == "add" and tag in ("playcount", "playtime"):
        return existing + imported
    # Default ("max", and always max for lastplayed/rating in "add" mode)
    return max(existing, imported)


def load_stats_json(stats_file: Path) -> dict[str, dict[str, int]]:
    """Load and normalize a stats JSON mapping ``{dap_path: {playcount, lastplayed, ...}}``."""
    raw = json.loads(stats_file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object mapping path -> stats in {stats_file}")

    normalized: dict[str, dict[str, int]] = {}
    for path, fields in raw.items():
        if not isinstance(path, str) or not isinstance(fields, dict):
            continue
        converted: dict[str, int] = {}
        for tag in IMPORTABLE_TAGS:
            if tag in fields and fields[tag] is not None:
                v = _to_rockbox_value(tag, fields[tag])
                if v > 0:
                    converted[tag] = v
        if converted:
            normalized[_norm_key(path)] = converted
    return normalized


def apply_imported_stats(
    db: Any,
    stats_by_path: dict[str, dict[str, int]],
    mode: MergeMode = "max",
) -> ImportStatsResult:
    """Apply ``stats_by_path`` onto in-memory ``Database`` entries."""
    result = ImportStatsResult(total_input_records=len(stats_by_path))
    claimed: set[str] = set()

    for entry in db.index.entries:
        if entry.is_deleted():
            continue
        result.total_db_entries += 1
        path = str(entry.path)
        if not path:
            continue
        key = _norm_key(path)
        incoming = stats_by_path.get(key)
        if incoming is None:
            continue

        claimed.add(key)
        result.matched += 1
        changed = False
        for tag, imported_val in incoming.items():
            try:
                existing_val = int(entry[tag] or 0)
            except (KeyError, AttributeError, TypeError, ValueError):
                existing_val = 0
            new_val = _merge_value(tag, existing_val, imported_val, mode)
            if new_val != existing_val:
                entry[tag] = new_val
                changed = True

        if changed:
            try:
                entry["flag"] = int(entry["flag"] or 0) | FLAG_DIRTYNUM
            except (KeyError, AttributeError, TypeError, ValueError):
                pass
            result.updated += 1
        else:
            result.unchanged += 1

    result.unmatched_input = len(stats_by_path) - len(claimed)
    return result
