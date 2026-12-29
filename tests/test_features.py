import os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVO_DATA_DIR"] = tempfile.mkdtemp()
os.environ.update(ADMIN_PASSWORD="test-admin-pw-123", SECRET_KEY="k" * 40)
import app as A  # noqa: E402
import db  # noqa: E402


class ArchiveSearchTests(unittest.TestCase):
    def test_archive_pages_render_with_and_without_query(self):
        db.init_db()
        c = A.app.test_client()
        for url in ("/archive", "/archive?q=kasih", "/umum/archive", "/umum/archive?q=zzzz"):
            r = c.get(url)
            self.assertEqual(r.status_code, 200, url)
        self.assertIn(b"No devotions match", c.get("/archive?q=zzzz").data)


class AnnouncementTests(unittest.TestCase):
    def test_announcement_text(self):
        db.init_db()
        data = {"days": [{"date": "Senin, 1 Juni 2026", "theme": "Kasih", "verse": "Yoh 3:16"}]}
        dev = {"slug": "wk", "division": "ay", "week": "Week 1", "period": "1-7 Juni", "title": "Judul", "data": data}
        txt = A.announcement_text(dev, "https://devo.example/")
        self.assertIn("• Senin, 1 Juni 2026: Kasih (Yoh 3:16)", txt)
        self.assertIn("https://devo.example/d/wk", txt)
        self.assertIn("https://devo.example/d/wk/pdf", txt)
        dev["division"] = "umum"
        self.assertIn("/umum/d/wk", A.announcement_text(dev, "https://x/"))

    def test_announce_requires_login_and_404(self):
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/announce/nope").status_code, 404)
        c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})
        self.assertEqual(c.get("/admin/announce/nope").status_code, 404)
