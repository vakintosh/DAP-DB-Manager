"""Import external runtime statistics into an existing Rockbox database."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from rich.console import Console

from ...database import Database
from ...database.stats_importer import MergeMode, apply_imported_stats, load_stats_json
from ..utils import ExitCode


def cmd_import_stats(args: argparse.Namespace) -> None:
    """Merge playcount/lastplayed/rating/playtime from a JSON file into a Rockbox DB."""
    db_dir = Path(args.db_dir).resolve()
    stats_file = Path(args.stats).resolve()
    output_dir = (
        Path(args.output).resolve() if getattr(args, "output", None) else db_dir
    )
    mode: MergeMode = getattr(args, "merge", "max")
    dry_run: bool = bool(getattr(args, "dry_run", False))
    use_json: bool = bool(getattr(args, "json", False))

    console = Console(quiet=use_json)

    if not db_dir.is_dir() or not (db_dir / "database_idx.tcd").exists():
        msg = f"Rockbox database not found in: {db_dir}"
        if use_json:
            print(
                json.dumps(
                    {"status": "error", "error": "invalid_input", "message": msg}
                )
            )
        else:
            logging.error(msg)
        sys.exit(ExitCode.INVALID_INPUT)

    if not stats_file.is_file():
        msg = f"Stats JSON file not found: {stats_file}"
        if use_json:
            print(
                json.dumps(
                    {"status": "error", "error": "invalid_input", "message": msg}
                )
            )
        else:
            logging.error(msg)
        sys.exit(ExitCode.INVALID_INPUT)

    try:
        stats_by_path = load_stats_json(stats_file)
    except Exception as exc:
        msg = f"Failed to parse stats JSON {stats_file}: {exc}"
        if use_json:
            print(
                json.dumps({"status": "error", "error": "data_error", "message": msg})
            )
        else:
            logging.error(msg)
        sys.exit(ExitCode.DATA_ERROR)

    db = Database.read(str(db_dir), callback=lambda *a, **k: None)
    result = apply_imported_stats(db, stats_by_path, mode=mode)

    if not dry_run and result.updated > 0:
        output_dir.mkdir(parents=True, exist_ok=True)
        db.write(str(output_dir), callback=lambda *a, **k: None)

    payload = {
        "status": "success",
        "dry_run": dry_run,
        "merge": mode,
        "db_dir": str(db_dir),
        "output_dir": str(output_dir),
        "total_db_entries": result.total_db_entries,
        "total_input_records": result.total_input_records,
        "matched": result.matched,
        "updated": result.updated,
        "unchanged": result.unchanged,
        "unmatched_input": result.unmatched_input,
    }

    if use_json:
        print(json.dumps(payload, indent=2))
    else:
        action = "Would update" if dry_run else "Updated"
        console.print(
            f"[green]{action} {result.updated:,} entries[/green] "
            f"(matched {result.matched:,} / {result.total_input_records:,} input records, "
            f"{result.unchanged:,} unchanged, {result.unmatched_input:,} unmatched, "
            f"merge={mode}, db_entries={result.total_db_entries:,})"
        )
