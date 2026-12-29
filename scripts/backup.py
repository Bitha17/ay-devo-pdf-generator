"""Full backup: every table as JSON plus every stored file, into one folder.

Usage (from the repo root, with the same env the app uses):
    TURSO_DATABASE_URL=... TURSO_AUTH_TOKEN=... DEVO_STORAGE=db \
        python scripts/backup.py [output_dir]

Writes <output_dir>/devo-backup-<UTC timestamp>/ with data.json and files/.
Contains password hashes and uploads: keep it private (it is not in git).
"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db  # noqa: E402
import storage  # noqa: E402

TABLES = ("devotions", "contributors", "umum_weeks", "day_drafts", "pdf_templates")


def dump(out_root):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = os.path.join(out_root, f"devo-backup-{stamp}")
    os.makedirs(os.path.join(out, "files"))
    data, keys = {}, set()
    with db._connect() as conn:
        for t in TABLES:
            rows = [dict(r) for r in conn.execute(f"SELECT * FROM {t}")]
            data[t] = rows
        for r in data["devotions"]:
            for col in ("pdf_path", "image_path", "hero_path"):
                if r.get(col):
                    keys.add(storage.key_for(r[col]))
    keys.add("static/bg.png")
    with open(os.path.join(out, "data.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    saved = 0
    for key in sorted(keys):
        blob = storage.store.get_bytes(key) if storage.store.exists(key) else None
        if blob is None:
            continue
        dest = os.path.join(out, "files", key)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(blob)
        saved += 1
    return out, {t: len(v) for t, v in data.items()}, saved


if __name__ == "__main__":
    path, counts, nfiles = dump(sys.argv[1] if len(sys.argv) > 1 else "backups")
    print("Backup written to", path)
    print("rows:", counts, "| files:", nfiles)
