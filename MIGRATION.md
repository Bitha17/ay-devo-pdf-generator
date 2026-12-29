# Free-tier migration plan (off PythonAnywhere)

Branch: `migrate-free-tier`. PythonAnywhere stays live and unchanged until Phase 5 is verified.
Production backup (taken 2026-11-21): `../pa-backup-2026-11-21/data/` (devo.db, bg.png, 34 PDFs, 51 uploads).
Note: production is an OLDER version of the code (only the `devotions` table exists there);
the new code creates the contributor/draft/analytics tables on first start via `init_db()`.

| Phase | What | Status |
|---|---|---|
| 0 | Back up production data | done |
| 1 | `storage.py` (local + Turso blobs `DEVO_STORAGE=db` + optional Cloudflare R2), app/db use storage keys | **code done, local-backend tested; R2 untested (needs credentials)** |
| 2 | Database: SQLite -> Turso (libSQL), import script for devo.db | **code done; tested on SQLite and on libsql with a local file; real Turso untested (needs URL + token)** |
| 3 | Analytics: PA access-log importer removed; visits logged in-app to `access_events` | **done, tested (SQLite + libsql)** |
| 4 | Deploy Flask app on Render free (env vars, uptime pinger) | todo |
| 5 | (dropped) static reader on Cloudflare Pages: free uptime pinger keeps Render awake instead | dropped |

## Storage (Phase 1)
- `DEVO_STORAGE=local` (default) or `r2`. R2 needs `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`,
  `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`. `DEVO_DATA_DIR` overrides the local data folder.
- DB columns `pdf_path` / `image_path` / `hero_path` now hold keys (`pdfs/<slug>.pdf`,
  `uploads/<slug>_cover_<name>`). Legacy absolute paths still resolve via `storage.key_for()`,
  so the production DB works without a rewrite.
- To move existing files to R2: upload `data/pdfs/*`, `data/uploads/*` and `data/bg.png`
  to the bucket under the same relative keys.
- Tests: `.venv/bin/python -m unittest tests.test_storage`.

## Design notes
- Scheduled content must NOT be exposed in a public manifest before `publish_at`
  (the app currently 404s it). Phase 5 therefore needs a cron that rebuilds the manifest.
- Keep the old link live until Phase 5; avoid changing the Linktree link twice.

## Database (Phase 2)
- `TURSO_DATABASE_URL` (+ `TURSO_AUTH_TOKEN`) switches `db.py` to Turso; unset = local `data/devo.db`.
- `dbconn.py` adapts the `libsql` client to what `db.py` expects (dict-style rows, `:named`
  params, `sqlite3.IntegrityError`, commit/rollback + close on `with`). `libsql` has no macOS
  wheel for Python 3.14 (use 3.12/3.13 locally); Linux wheels exist for 3.11-3.14 (Render is fine).
- Tests: `python -m unittest tests.test_db` (SQLite) and
  `TEST_LIBSQL_FILE=1 <py3.13 venv with libsql> -m unittest tests.test_db` (libsql engine).
- Data move (run once credentials exist; both scripts support `--dry-run` and are re-runnable):
  1. `python scripts/import_db.py ../pa-backup-2026-11-21/data/devo.db`  (with TURSO_* set)
  2. `python scripts/upload_to_r2.py ../pa-backup-2026-11-21/data`      (with DEVO_STORAGE=r2 + R2_* set)

## Decision 2026-12-29: no Cloudflare
User wants everything free with no card on file; R2 asks for a card. Files go into Turso
(`DEVO_STORAGE=db`, table `files`; 86 files = 74 MB, free quota ~5 GB). Move files with
`scripts/upload_files.py` (replaces upload_to_r2.py). Need a periodic export as backup.

## Turso gotcha: one process, writers take turns (found 2026-12-29)
A Turso write transaction stays open across several network round trips; a second concurrent
writer blocks ~10 s, then fails with SQLITE_BUSY and its write is lost. `dbconn.py` therefore
serialises writers with a process-wide lock (reads are not blocked). This only works with ONE
server process: run gunicorn with `--workers 1 --threads 4` (never several workers).
Measured from Jakarta to Singapore: ~40 ms per query, pages 200-330 ms, PDF 350-420 ms.
