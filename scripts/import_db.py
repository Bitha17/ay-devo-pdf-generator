"""Copy a SQLite devo.db (e.g. the PythonAnywhere backup) into the configured DB.

    python scripts/import_db.py ../pa-backup-2026-11-21/data/devo.db [--dry-run]

The target is whatever db.py connects to: a local data/devo.db, or Turso when
TURSO_DATABASE_URL / TURSO_AUTH_TOKEN are set.  Tables are created first by
db.init_db().  Rows are copied with INSERT OR REPLACE (ids kept), so re-running
is safe.  Legacy absolute file paths in `devotions` become storage keys.
"""
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402  (creates the schema on import)
from storage import key_for  # noqa: E402

TABLES = ["devotions", "contributors", "umum_weeks", "day_drafts", "access_events"]
PATH_COLUMNS = {"devotions": ("pdf_path", "image_path", "hero_path")}


def main(source, dry_run):
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    have = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    with db._connect() as dst:
        for table in TABLES:
            if table not in have:
                print(f"{table:14} not in source - skipped")
                continue
            dst_cols = {r["name"] for r in dst.execute(f"PRAGMA table_info({table})").fetchall()}
            rows = src.execute(f"SELECT * FROM {table}").fetchall()
            cols = [c for c in rows[0].keys() if c in dst_cols] if rows else []
            for row in rows:
                values = []
                for c in cols:
                    v = row[c]
                    if c in PATH_COLUMNS.get(table, ()):
                        v = key_for(v)
                    values.append(v)
                if not dry_run:
                    dst.execute(
                        f"INSERT OR REPLACE INTO {table} ({', '.join(cols)}) "
                        f"VALUES ({', '.join('?' for _ in cols)})", values)
            print(f"{table:14} {len(rows):5} row(s) {'(dry run)' if dry_run else 'copied'}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    main(args[0], "--dry-run" in sys.argv)
