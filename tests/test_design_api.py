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


class DesignImageUploadTests(unittest.TestCase):
    def setUp(self):
        db.init_db()
        self.admin = A.app.test_client()
        self.admin.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})

    def test_upload_use_in_template_and_render(self):
        import io, re
        png = open(os.path.join(A.BASE_DIR, "static", "bg.png"), "rb").read()
        r = self.admin.post("/admin/design/api/upload", content_type="multipart/form-data",
                            data={"file": (io.BytesIO(png), "x.png")})
        self.assertEqual(r.status_code, 200)
        ref = r.get_json()["ref"]
        self.assertTrue(ref.startswith("designs/"))
        self.assertIn(ref, self.admin.get("/admin/design/api/assets").get_json()["images"])
        self.assertEqual(self.admin.get("/admin/design/upload/" + ref.split("/")[1]).status_code, 200)
        tpl = templates_default.ay()
        tpl["day"]["elements"].append({"type": "image", "id": "logo", "x": 10, "y": 10, "w": 80, "h": 80, "ref": ref})
        r = post(self.admin, "/admin/design/api/preview", {"division": "ay", "template": tpl})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertGreater(len(r.data), 10000)

    def test_upload_rejects_bad_files_and_anon(self):
        import io
        bad = self.admin.post("/admin/design/api/upload", content_type="multipart/form-data",
                              data={"file": (io.BytesIO(b"not an image"), "x.png")})
        self.assertEqual(bad.status_code, 400)
        exe = self.admin.post("/admin/design/api/upload", content_type="multipart/form-data",
                              data={"file": (io.BytesIO(b"MZ"), "x.exe")})
        self.assertEqual(exe.status_code, 400)
        anon = A.app.test_client().post("/admin/design/api/upload", content_type="multipart/form-data",
                                        data={"file": (io.BytesIO(b"x"), "x.png")})
        self.assertEqual(anon.status_code, 401)
        self.assertEqual(self.admin.get("/admin/design/upload/..%2Fsecret").status_code, 404)


class CopyDesignTests(unittest.TestCase):
    def test_copy_to_other_division_makes_draft(self):
        import templates_default
        c = A.app.test_client()
        with c.session_transaction() as s:
            s["admin"] = True
        tpl = templates_default.ay()
        r = c.post("/admin/design/api/copy", json={"to": "umum", "name": "Mine", "from": "ay", "template": tpl})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual((j["division"], j["status"]), ("umum", "draft"))
        got = c.get(f"/admin/design/api/template/{j['id']}").get_json()
        self.assertEqual(got["division"], "umum")
        self.assertEqual(got["template"]["division"], "umum")
        self.assertEqual(c.post("/admin/design/api/copy", json={"to": "bad", "template": tpl}).status_code, 400)
        c.delete(f"/admin/design/api/template/{j['id']}")
