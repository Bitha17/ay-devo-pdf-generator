import json, os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("DEVO_DATA_DIR", tempfile.mkdtemp())
import db  # noqa: E402
import pdfgen  # noqa: E402
import templates_default  # noqa: E402

DAY = {"date": "Minggu, 7 Juni 2026", "author": "", "theme": "Tema", "verse": "Yunus 1:1",
       "key_message": "Pesan", "context": "Konteks", "firman_kristus": "Firman", "m1": "m1",
       "m3": "m3", "m4": "a\nb", "questions": ["q1", "q2"], "aplikasi": ["a1"]}
DATA = {"week": "Week 2", "month": "Juni 2026", "period": "7-13 Juni", "title": "T", "days": [DAY]}
COVER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "bg.png")


class TemplateStoreTests(unittest.TestCase):
    def test_publish_archives_previous_live(self):
        db.init_db()
        a = db.save_template("ay", "A", templates_default.ay(), author="admin")
        b = db.save_template("ay", "B", templates_default.ay())
        db.publish_template(a)
        self.assertEqual(db.get_live_template("ay")[0], a)
        db.publish_template(b)
        self.assertEqual(db.get_live_template("ay")[0], b)
        self.assertEqual(db.get_template(a)["status"], "archived")
        self.assertIsNone(db.get_live_template("umum"))


class BuildPdfTests(unittest.TestCase):
    def test_default_template_renders(self):
        for div in ("ay", "umum"):
            buf, name = pdfgen.build_pdf(div, DATA, COVER, "static/bg.png" if div == "ay" else None)
            self.assertTrue(buf.read(5).startswith(b"%PDF"))

    def test_falls_back_to_builtin_design_when_template_is_broken(self):
        with mock.patch("pdfgen.render.render_pdf", side_effect=RuntimeError("boom")):
            buf, _ = pdfgen.build_pdf("ay", DATA, COVER, "static/bg.png")
        self.assertTrue(buf.read(5).startswith(b"%PDF"))

    def test_template_override_is_used(self):
        tpl = templates_default.umum()
        tpl["day"]["elements"] = []
        buf, _ = pdfgen.build_pdf("umum", DATA, COVER, template=tpl)
        self.assertTrue(buf.read(5).startswith(b"%PDF"))



class MultiPageTests(unittest.TestCase):
    def _pages(self, tpl, days=2):
        import re
        data = dict(DATA, days=[DAY] * days)
        buf, _ = pdfgen.build_pdf("ay", data, COVER, template=tpl)
        return len(re.findall(rb"/Type\s*/Page[^s]", buf.read()))

    def test_extra_pages_multiply_per_day(self):
        import render
        tpl = templates_default.ay()
        self.assertEqual(self._pages(tpl), 3)  # cover + 2 days
        tpl["extra_pages"] = [{"background": {"type": "color", "value": "#EEEEEE"},
                               "elements": [{"type": "text", "id": "t", "x": 50, "y": 50, "w": 300, "h": 30,
                                             "bind": "day.theme", "size": 14}]}]
        tpl = render.validate_template(tpl)
        self.assertEqual(len(tpl["extra_pages"]), 1)
        self.assertEqual(self._pages(tpl), 5)  # cover + 2 days x 2 pages

    def test_designed_cover(self):
        import render
        tpl = templates_default.ay()
        tpl["cover"] = {"background": {"type": "image", "ref": "cover"},
                        "elements": [{"type": "text", "id": "title", "x": 60, "y": 300, "w": 470, "h": 80,
                                      "bind": "title", "size": 30, "color": "#FFFFFF"}]}
        tpl = render.validate_template(tpl)
        self.assertIn("cover", tpl)
        self.assertEqual(self._pages(tpl), 3)  # still cover + 2 days
        self.assertNotIn("cover", render.validate_template(templates_default.ay()))

    def test_too_many_extra_pages_rejected(self):
        import render
        tpl = templates_default.ay()
        tpl["extra_pages"] = [{"elements": []}] * 6
        with self.assertRaises(render.TemplateError):
            render.validate_template(tpl)

if __name__ == "__main__":
    unittest.main()
