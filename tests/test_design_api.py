import json, os, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DEVO_DATA_DIR"] = tempfile.mkdtemp()
os.environ.update(ADMIN_PASSWORD="test-admin-pw-123", SECRET_KEY="k" * 40)
import app as A  # noqa: E402
import db  # noqa: E402
import templates_default  # noqa: E402


def post(c, url, body):
    return c.post(url, data=json.dumps(body), content_type="application/json")


class DesignApiTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        self.admin = A.app.test_client()
        self.admin.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})
        self.anon = A.app.test_client()

    def test_anonymous_is_refused(self):
        self.assertEqual(self.anon.get("/admin/design/api/templates").status_code, 401)
        self.assertEqual(post(self.anon, "/admin/design/api/preview", {"template": {}}).status_code, 401)

    def test_save_then_publish_and_live_never_edited_in_place(self):
        tpl = templates_default.ay()
        r = post(self.admin, "/admin/design/api/template", {"division": "ay", "name": "v1", "template": tpl})
        self.assertEqual(r.status_code, 200)
        tid = r.get_json()["id"]
        self.assertEqual(post(self.admin, f"/admin/design/api/publish/{tid}", {}).status_code, 200)
        self.assertEqual(self.admin.get("/admin/design/api/templates?division=ay").get_json()["live_id"], tid)
        r2 = post(self.admin, "/admin/design/api/template", {"division": "ay", "id": tid, "name": "v2", "template": tpl})
        self.assertNotEqual(r2.get_json()["id"], tid)  # saved as a new draft
        self.assertEqual(db.get_template(tid)["name"], "v1")
        self.assertEqual(self.admin.delete(f"/admin/design/api/template/{tid}").status_code, 403)

    def test_editor_page_and_sample(self):
        self.assertEqual(self.anon.get("/admin/design").status_code, 302)
        r = self.admin.get("/admin/design?division=umum")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"design.js", r.data)
        j = self.admin.get("/admin/design/api/sample/ay").get_json()
        self.assertIn("day", j)
        self.assertEqual(self.anon.get("/admin/design/api/sample/ay").status_code, 401)
        r = self.admin.get("/admin/design/cover/ay")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.mimetype.startswith("image/"))
        self.assertEqual(self.anon.get("/admin/design/cover/ay").status_code, 302)

    def test_invalid_template_rejected(self):
        bad = templates_default.ay()
        bad["day"]["elements"][0]["font"] = "NoSuchFont"
        r = post(self.admin, "/admin/design/api/template", {"division": "ay", "template": bad})
        self.assertEqual(r.status_code, 400)

    def test_preview_returns_pdf_for_both_divisions(self):
        for div, tpl in (("ay", templates_default.ay()), ("umum", templates_default.umum())):
            r = post(self.admin, "/admin/design/api/preview", {"division": div, "template": tpl})
            self.assertEqual(r.status_code, 200, r.data[:200])
            self.assertTrue(r.data.startswith(b"%PDF"))

    def test_contributor_can_only_draft(self):
        from werkzeug.security import generate_password_hash
        db.create_contributor("W", "w@example.com", generate_password_hash("pw-w-12345"), "writer", "ay")
        c = A.app.test_client()
        c.post("/login", data={"mode": "contributor", "email": "w@example.com", "password": "pw-w-12345"})
        tpl = templates_default.ay()
        tid = post(c, "/admin/design/api/template", {"division": "ay", "template": tpl}).get_json()["id"]
        self.assertEqual(db.get_template(tid)["status"], "draft")
        # publishing is admin-only: contributors get redirected to the admin login
        self.assertEqual(post(c, f"/admin/design/api/publish/{tid}", {}).status_code, 302)
        self.assertNotEqual(db.get_template(tid)["status"], "live")
        # a contributor cannot read someone else's draft
        other = post(self.admin, "/admin/design/api/template", {"division": "ay", "template": tpl}).get_json()["id"]
        self.assertEqual(c.get(f"/admin/design/api/template/{other}").status_code, 403)


if __name__ == "__main__":
    unittest.main()
