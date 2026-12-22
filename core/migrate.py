"""Command line entry point for AIOS-Mail database initialization and P1 import."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import migrations


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="AIOS-Mail SQLite initialization and migration")
    result.add_argument("--init", action="store_true", help="initialize the target database")
    result.add_argument("--db", required=True, help="target aios-mail.db path")
    result.add_argument("--source-root", help="explicit P1 source directory")
    result.add_argument("--import-p1", action="store_true", help="import P1 drafts, legacy state, and triage cache")
    result.add_argument("--account-id", default="migrated", help="account id used for legacy cursor import")
    result.add_argument("--drafts-db", help="explicit drafts.db mapping")
    result.add_argument("--legacy-db", help="explicit legacy state database mapping")
    result.add_argument("--triage-cache", help="explicit triage cache mapping")
    return result


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if not args.init and not args.import_p1:
            raise migrations.MigrationError("choose_init_or_import_p1")
        result = migrations.initialize(args.db) if args.init else None
        if args.import_p1:
            if not args.source_root:
                raise migrations.MigrationError("source_root_required_for_import")
            result = migrations.import_p1(
                args.db,
                source_root=args.source_root,
                account_id=args.account_id,
                drafts_path=args.drafts_db,
                legacy_state_path=args.legacy_db,
                triage_cache_path=args.triage_cache,
            )
        print(json.dumps({"ok": True, "result": result}, ensure_ascii=False, sort_keys=True))
        return 0
    except (migrations.MigrationError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, sort_keys=True))
        return 1


if __name__ == "__main__":
    sys.exit(main())
