"""Upload a data/ folder (pdfs/, uploads/, bg.png) to the configured storage backend.

    # into Turso (no extra account):
    DEVO_STORAGE=db TURSO_DATABASE_URL=... TURSO_AUTH_TOKEN=... \
    python scripts/upload_files.py ../pa-backup-2026-11-21/data [--dry-run]
    # or into Cloudflare R2: DEVO_STORAGE=r2 plus the R2_* variables

Keys mirror the relative paths, which is what the database stores.
Existing objects with the same key are overwritten (safe to re-run).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def files(root):
    for sub in ("pdfs", "uploads"):
        base = os.path.join(root, sub)
        for name in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            path = os.path.join(base, name)
            if os.path.isfile(path) and not name.endswith(".tmp"):
                yield f"{sub}/{name}", path
    bg = os.path.join(root, "bg.png")
    if os.path.isfile(bg):
        yield "bg.png", bg


def main(root, dry_run):
    items = list(files(root))
    total = sum(os.path.getsize(p) for _, p in items)
    print(f"{len(items)} file(s), {total / 1e6:.1f} MB")
    if dry_run:
        for key, _ in items:
            print("  would upload", key)
        return
    from storage import store
    if store.name == "local":
        sys.exit("Set DEVO_STORAGE=db (or r2) first - this would copy onto itself.")
    for i, (key, path) in enumerate(items, 1):
        with open(path, "rb") as f:
            store.put_bytes(key, f.read())
        print(f"[{i}/{len(items)}] {key}")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 1:
        sys.exit(__doc__)
    main(args[0], "--dry-run" in sys.argv)
