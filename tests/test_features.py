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
