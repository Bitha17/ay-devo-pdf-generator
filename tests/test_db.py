"""DB-layer test. Runs on SQLite by default; set TURSO_DATABASE_URL (a local
file path also works with libsql) to run the same assertions on libsql."""
import os, sys, tempfile, unittest
from datetime import datetime, timezone, date, timedelta

_tmp = tempfile.mkdtemp()
os.environ["DEVO_DATA_DIR"] = _tmp
if os.environ.get("TEST_LIBSQL_FILE"):
    os.environ["TURSO_DATABASE_URL"] = os.path.join(_tmp, "libsql.db")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import db, dbconn  # noqa: E402


class DbTests(unittest.TestCase):
    def test_backend(self):
        with db._connect() as c:
            self.assertEqual(c.remote, bool(os.environ.get("TEST_LIBSQL_FILE")))

    def test_devotion_roundtrip_and_schedule(self):
        past = datetime.now(timezone.utc) - timedelta(days=1)
        future = datetime.now(timezone.utc) + timedelta(days=7)
        parsed = {"days": [{"date": "Senin, 5 Januari 2026"}], "title": "t"}
        db.upsert_devotion("a", "A", "W1", "Januari 2026", "p", past, parsed, "pdfs/a.pdf", "uploads/a.jpg", None)
        db.upsert_devotion("b", "B", "W2", "Januari 2026", "p", future, parsed, "pdfs/b.pdf", None, None)
        pub = db.list_published()
        self.assertEqual([d["slug"] for d in pub], ["a"])
        self.assertEqual(pub[0]["data"]["title"], "t")               # JSON column -> dict
        self.assertIsNone(db.get_by_slug("b"))                       # scheduled: hidden
        self.assertEqual(db.get_by_slug("b", include_unpublished=True)["slug"], "b")
        db.upsert_devotion("a", "A2", "W1", "Januari 2026", "p", past, parsed, "pdfs/a.pdf", None, None)
        self.assertEqual(db.get_by_slug("a")["title"], "A2")          # upsert replaces
        db.delete_by_slug("b")
        self.assertIsNone(db.get_by_slug("b", include_unpublished=True))

    def test_contributors_integrity_error(self):
        db.create_contributor("W", "w@x.com", "hash", "writer", "umum")
        db.create_contributor("L", "l@x.com", "hash", "lead", "umum")
        w = db.get_contributor_by_email("W@X.com")
        self.assertEqual(w["name"], "W")
        # moving onto another account's email must be refused, not crash
        self.assertFalse(db.update_contributor(w["id"], "W", "l@x.com", "writer", "umum"))
        self.assertTrue(db.update_contributor(w["id"], "W2", "w2@x.com", "writer", "umum"))
        with self.assertRaises(Exception) as ctx:
            db.create_contributor("dup", "l@x.com", "hash", "writer", "umum")
        import sqlite3
        self.assertIsInstance(ctx.exception, sqlite3.IntegrityError)

    def test_week_drafts_versioning(self):
        wid = db.create_week(date(2026, 3, 2), [("Senin", "2 Maret"), ("Selasa", "3 Maret")], "umum")
        days = db.list_day_drafts(wid)
        self.assertEqual([d["day_name"] for d in days], ["Senin", "Selasa"])
        self.assertEqual(days[0]["questions"], [])
        d0 = days[0]["id"]
        self.assertTrue(db.save_draft_content(d0, "T", "Yoh 3:16", "c", "fk", [{"text": "q", "verse": "v"}], "draft", expected_version=1))
        self.assertFalse(db.save_draft_content(d0, "T2", "", "", "", [], "draft", expected_version=1))  # stale
        got = db.get_day_draft(d0)
        self.assertEqual((got["theme"], got["version"], got["questions"][0]["verse"]), ("T", 2, "v"))
        self.assertEqual(db.list_weeks("umum")[0]["id"], wid)

    def test_record_and_summarise_visits(self):
        tok = db.visitor_token("salt", "5.6.7.8")
        self.assertEqual(tok, db.visitor_token("salt", "5.6.7.8"))
        self.assertNotIn("5.6.7.8", tok)
        db.record_access("GET", "/umum", 200, 12.3, 1234, tok)
        db.record_access("GET", "/umum", 200, 10.0, 1234, db.visitor_token("salt", "9.9.9.9"))
        db.record_access("GET", "/nope", 404, 1.0, 10, tok)
        a = db.access_analytics(days=3650)
        self.assertEqual((a["summary"]["requests"], a["summary"]["visitors"], a["summary"]["errors"]), (3, 2, 1))


class Adapter(unittest.TestCase):
    def test_row_access_styles(self):
        r = dbconn.Row([("a", 1), ("b", 2)])
        self.assertEqual((r["a"], r[1], dict(r), list(r.keys())), (1, 2, {"a": 1, "b": 2}, ["a", "b"]))


if __name__ == "__main__":
    unittest.main()


class SearchTests(unittest.TestCase):
    def test_search_matches_any_day_text_and_requires_all_words(self):
        devs = [
            {"slug": "a", "title": "Rekonsiliasi", "period": "1-7 Juni", "data": {"days": [
                {"date": "Senin", "theme": "Undangan", "verse": "Matius 22", "questions": ["Siapa yang diundang?"]}]}},
            {"slug": "b", "title": "", "period": "8-14 Juni", "data": {"days": [{"theme": "Kasih", "verse": "Yohanes 3"}]}},
        ]
        self.assertEqual(len(db.search_devotions(devs, "")), 2)
        r = db.search_devotions(devs, "matius undangan")
        self.assertEqual([d["slug"] for d, _ in r], ["a"])
        self.assertEqual(len(r[0][1]), 1)
        self.assertEqual(db.search_devotions(devs, "matius yohanes"), [])
        self.assertEqual([d["slug"] for d, _ in db.search_devotions(devs, "KASIH")], ["b"])
