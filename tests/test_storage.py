import os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import storage


class KeyFor(unittest.TestCase):
    def test_legacy_absolute_path(self):
        p = "/home/tabithapermalla/ay-devo-pdf-generator/data/pdfs/week-4.pdf"
        self.assertEqual(storage.key_for(p), "pdfs/week-4.pdf")

    def test_already_a_key(self):
        self.assertEqual(storage.key_for("uploads/a.jpg"), "uploads/a.jpg")

    def test_none(self):
        self.assertIsNone(storage.key_for(None))
        self.assertIsNone(storage.key_for(""))

    def test_mac_path(self):
        p = "/Users/x/Documents/Devo/ay-devo-pdf-generator/data/uploads/c.png"
        self.assertEqual(storage.key_for(p), "uploads/c.png")


class Local(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = storage.LocalStorage(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_roundtrip_and_legacy_path(self):
        self.s.put_bytes("pdfs/a.pdf", b"%PDF-1")
        self.assertTrue(self.s.exists("pdfs/a.pdf"))
        self.assertEqual(self.s.get_bytes("pdfs/a.pdf"), b"%PDF-1")
        legacy = "/old/place/data/pdfs/a.pdf"
        self.assertTrue(self.s.exists(legacy))

    def test_delete_missing_is_silent(self):
        self.s.delete("pdfs/nope.pdf")
        self.s.delete(None)

    def test_overwrite_is_atomic_no_tmp_left(self):
        self.s.put_bytes("pdfs/a.pdf", b"1")
        self.s.put_bytes("pdfs/a.pdf", b"22")
        self.assertEqual(os.listdir(os.path.join(self.tmp.name, "pdfs")), ["a.pdf"])

    def test_traversal_blocked(self):
        with self.assertRaises(ValueError):
            self.s.put_bytes("../evil.txt", b"x")

    def test_local_copy_is_readable(self):
        self.s.put_bytes("uploads/i.jpg", b"jpg")
        with self.s.local_copy("uploads/i.jpg") as p:
            self.assertEqual(open(p, "rb").read(), b"jpg")

    def test_content_type(self):
        self.assertEqual(self.s.content_type("pdfs/a.pdf"), "application/pdf")


if __name__ == "__main__":
    unittest.main()


class DbStorageTests(unittest.TestCase):
    def setUp(self):
        import dbconn
        self.dir = tempfile.mkdtemp()
        self.s = storage.DbStorage(lambda: dbconn.connect(os.path.join(self.dir, "t.db")))

    def test_roundtrip_binary_overwrite_delete(self):
        blob = bytes(range(256)) * 100
        self.s.put_bytes("pdfs/a.pdf", blob)
        self.assertEqual(self.s.get_bytes("pdfs/a.pdf"), blob)
        self.assertTrue(self.s.exists("/home/x/data/pdfs/a.pdf"))   # legacy path -> key
        self.s.put_bytes("pdfs/a.pdf", b"new")
        self.assertEqual(self.s.get_bytes("pdfs/a.pdf"), b"new")
        with self.s.local_copy("pdfs/a.pdf") as p:
            self.assertEqual(open(p, "rb").read(), b"new")
        self.s.delete("pdfs/a.pdf"); self.s.delete("pdfs/a.pdf")
        self.assertFalse(self.s.exists("pdfs/a.pdf"))
        with self.assertRaises(FileNotFoundError):
            self.s.get_bytes("pdfs/a.pdf")
