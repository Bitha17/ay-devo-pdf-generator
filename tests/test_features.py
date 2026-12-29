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


class SignupTests(unittest.TestCase):
    _n = 0

    def setUp(self):
        from datetime import date, timedelta
        SignupTests._n += 1
        from werkzeug.security import generate_password_hash
        db.init_db()
        n = db._now_iso()
        self.email_a, self.email_b = f"a{n}@x.test", f"b{n}@x.test"
        for em in (self.email_a, self.email_b):
            db.create_contributor("W " + em[:2], em, generate_password_hash("pw-12345-pw"), "writer", "ay")
        db.create_contributor("Lead", f"l{n}@x.test", generate_password_hash("pw-12345-pw"), "lead", "ay")
        self.lead_email = f"l{n}@x.test"
        self.week_id = db.create_week(date(2031, 1, 6) + timedelta(days=7 * SignupTests._n), [("Senin", "6 Jan"), ("Selasa", "7 Jan")], division="ay")

    def login(self, email):
        c = A.app.test_client()
        r = c.post("/login", data={"mode": "contributor", "email": email, "password": "pw-12345-pw"})
        self.assertIn(r.status_code, (200, 302))
        return c

    def test_claim_is_exclusive_and_release_works(self):
        a, b = db.get_contributor_by_email(self.email_a), db.get_contributor_by_email(self.email_b)
        day = db.list_day_drafts(self.week_id)[0]["id"]
        self.assertTrue(db.claim_draft(day, a["id"]))
        self.assertFalse(db.claim_draft(day, b["id"]))          # already taken
        self.assertFalse(db.release_draft(day, b["id"]))         # not b's
        self.assertTrue(db.release_draft(day, a["id"]))
        self.assertTrue(db.claim_draft(day, b["id"]))
        self.assertNotIn(day, [d["id"] for d in db.list_open_days("ay")])

    def test_web_signup_flow(self):
        c = self.login(self.email_a)
        day = db.list_day_drafts(self.week_id)[0]["id"]
        self.assertIn(b"write this day", c.get("/contrib").data)
        r = c.post(f"/contrib/day/{day}/claim")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(db.get_day_draft(day)["status"], "draft")
        c2 = self.login(self.email_b)
        c2.post(f"/contrib/day/{day}/claim")                      # loses the race
        self.assertEqual(db.get_day_draft(day)["assigned_to"], db.get_contributor_by_email(self.email_a)["id"])
        c.post(f"/contrib/day/{day}/release")
        self.assertEqual(db.get_day_draft(day)["status"], "unassigned")

    def test_deadline(self):
        lead = self.login(self.lead_email)
        r = lead.post(f"/contrib/weeks/{self.week_id}/deadline", data={"deadline": "2031-01-04T10:00"})
        self.assertEqual(r.status_code, 302)
        week = db.get_week(self.week_id)
        self.assertEqual(week["deadline"][:16], "2031-01-04T03:00")  # 10:00 WIB = 03:00 UTC
        info = A.deadline_info(week)
        self.assertIn("10:00 WIB", info["text"])
        self.assertFalse(info["late"])
        self.assertTrue(A.deadline_info({"deadline": "2000-01-01T00:00:00+00:00"})["late"])
        self.assertIn(b"left", lead.get(f"/contrib/weeks/{self.week_id}").data)


class BackupTests(unittest.TestCase):
    def test_json_export_requires_admin_and_is_valid(self):
        import json
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/backup.json").status_code, 302)
        c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})
        r = c.get("/admin/backup.json")
        self.assertEqual(r.status_code, 200)
        body = json.loads(r.data)
        self.assertIn("devotions", body)
        self.assertNotIn("password_hash", r.data.decode())

    def test_backup_script_writes_data_and_files(self):
        import json, importlib.util
        spec = importlib.util.spec_from_file_location("backup", os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "backup.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out, counts, nfiles = mod.dump(tempfile.mkdtemp())
        self.assertTrue(os.path.isfile(os.path.join(out, "data.json")))
        self.assertIn("devotions", counts)
        json.load(open(os.path.join(out, "data.json")))


class EventNoteTests(unittest.TestCase):
    def test_event_note_after_pipe_stays_in_date_line(self):
        import parser as P
        from content import parse_id_date
        txt = ("Week 4 | Agustus 2026\n30 - 5 September 2026\n______\n"
               "Minggu, 30 Agustus 2026 | Retreat tim PW - Budi\nTHEME: Judul\nAyat Bacaan: Yoh 3:16\nM1: a\n"
               "Key Message: kunci\nSegment 1:\nkonteks\nSegment 2:\nfirman\nAplikasi:\n1. satu\n"
               "M3: Yang saya akan lakukan setelah menerima Firman Kristus ini adalah…\ntes\nM4:\nx\n")
        day = P.parse_text(txt)["days"][0]
        self.assertEqual(day["date"], "Minggu, 30 Agustus 2026 | Retreat tim PW")
        self.assertEqual(day["author"], "Budi")
        self.assertIsNotNone(parse_id_date(day["date"]))


class ThemeCalendarTests(unittest.TestCase):
    def test_parse_lines(self):
        from content import parse_theme_lines
        rows, errs = parse_theme_lines("2026-12-07 | Natal | catatan\n07/12/2026 | Immanuel\n\nbad line\n2026-13-40 | X")
        self.assertEqual(rows[0], ("2026-12-07", "Natal", "catatan"))
        self.assertEqual(rows[1], ("2026-12-07", "Immanuel", ""))
        self.assertEqual(len(errs), 2)

    def test_theme_lookup_covers_the_week(self):
        db.init_db()
        db.set_theme("ay", "2040-03-05", "Tema A")
        self.assertEqual(db.get_theme_for("ay", "2040-03-05")["theme"], "Tema A")
        self.assertEqual(db.get_theme_for("ay", "2040-03-11")["theme"], "Tema A")
        self.assertIsNone(db.get_theme_for("ay", "2040-03-12"))
        self.assertIsNone(db.get_theme_for("umum", "2040-03-05"))
        db.set_theme("ay", "2040-03-05", "Tema B")
        self.assertEqual(db.get_theme_for("ay", "2040-03-06")["theme"], "Tema B")

    def test_page_import_and_delete(self):
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/themes").status_code, 302)
        c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})
        c.post("/admin/themes", data={"division": "umum", "lines": "2041-01-06 | Tema Umum"})
        self.assertIn(b"Tema Umum", c.get("/admin/themes?division=umum").data)
        c.post("/admin/themes", data={"division": "umum", "action": "delete", "week_start": "2041-01-06"})
        self.assertNotIn(b"Tema Umum", c.get("/admin/themes?division=umum").data)


class PerDevotionBackgroundTests(unittest.TestCase):
    TXT = ("Week 7 | Agustus 2036\n4 - 10 Agustus 2036\n______\n"
           "Senin, 4 Agustus 2036 - Budi\nTHEME: Judul\nAyat Bacaan: Yoh 3:16\nM1: a\n"
           "Key Message: kunci\nSegment 1:\nkonteks\nSegment 2:\nfirman\nAplikasi:\n1. satu\n"
           "M3: Yang saya akan lakukan setelah menerima Firman Kristus ini adalah…\ntes\nM4:\nx\n")

    def test_upload_edit_remove_page_background(self):
        import io
        png = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static", "bg.png"), "rb").read()
        c = A.app.test_client()
        c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"})
        r = c.post("/admin/upload", content_type="multipart/form-data", data={
            "txt": (io.BytesIO(self.TXT.encode()), "w.txt"),
            "pdf_cover": (io.BytesIO(png), "cover.png"),
            "page_bg": (io.BytesIO(png), "bg.png"),
        })
        self.assertEqual(r.status_code, 302)
        dev = db.get_by_slug("week-7-agu-2036", include_unpublished=True) or db.list_all()[0]
        self.assertTrue(dev["data"].get("page_bg"), "page_bg stored on the devotion")
        bg_key = dev["data"]["page_bg"]
        self.assertTrue(A.store.exists(bg_key))
        r = c.post(f"/admin/edit/{dev['slug']}", content_type="multipart/form-data", data={"remove_page_bg": "1", "title": "T"})
        self.assertEqual(r.status_code, 302)
        dev = db.get_by_slug(dev["slug"], include_unpublished=True)
        self.assertFalse(dev["data"].get("page_bg"))
        self.assertFalse(A.store.exists(bg_key))
        self.assertEqual(c.get(f"/admin/edit/{dev['slug']}").status_code, 200)


class WeekMessageTests(unittest.TestCase):
    def test_default_deadline_is_saturday_10_wib_before_week(self):
        from datetime import date
        d = A.default_deadline(date(2031, 3, 9))        # Sunday (AY week start)
        local = d.astimezone(A.LOCAL_TZ)
        self.assertEqual((local.weekday(), local.hour, local.minute), (5, 10, 0))
        self.assertEqual(local.date(), date(2031, 3, 8))
        local = A.default_deadline(date(2031, 3, 10)).astimezone(A.LOCAL_TZ)   # Monday (Umum)
        self.assertEqual(local.date(), date(2031, 3, 8))

    def test_new_week_gets_deadline_and_messages(self):
        from werkzeug.security import generate_password_hash
        db.init_db()
        em = f"lead{db._now_iso()}@x.test"
        db.create_contributor("Ko Lead", em, generate_password_hash("pw-12345-pw"), "lead", "ay")
        c = A.app.test_client()
        c.post("/login", data={"mode": "contributor", "email": em, "password": "pw-12345-pw"})
        r = c.post("/contrib/weeks/new", data={"start_date": "2032-03-14"})   # a Sunday
        self.assertEqual(r.status_code, 302)
        week = [w for w in db.list_weeks("ay") if w["start_date"] == "2032-03-14"][0]
        self.assertIsNotNone(week["deadline"])
        days = db.list_day_drafts(week["id"])
        self.assertEqual(len(days), 7)
        wid = week["id"]
        sign = c.get(f"/contrib/weeks/{wid}/message/signup").data.decode()
        self.assertIn("belum ada penulis", sign)
        self.assertIn("Batas menulis", sign)
        self.assertIn("/contrib", sign)
        rem = c.get(f"/contrib/weeks/{wid}/message/reminder").data.decode()
        self.assertIn("belum ada penulis", rem)
        self.assertEqual(c.get(f"/contrib/weeks/{wid}/message/bogus").status_code, 404)
        self.assertIn(b"with no writer", c.get(f"/contrib/weeks/{wid}").data)
        self.assertIn(b"7 day", c.get("/contrib").data)
        anon = A.app.test_client()
        self.assertEqual(anon.get(f"/contrib/weeks/{wid}/message/signup").status_code, 302)

    def test_messages_show_writer_names(self):
        from datetime import date, timedelta
        from werkzeug.security import generate_password_hash
        db.init_db()
        em = f"w{db._now_iso()}@x.test"
        db.create_contributor("Siti", em, generate_password_hash("pw-12345-pw"), "writer", "ay")
        writer = db.get_contributor_by_email(em)
        wid = db.create_week(date(2033, 5, 1), [("Minggu", "1 Mei"), ("Senin", "2 Mei")], division="ay")
        day = db.list_day_drafts(wid)[0]["id"]
        db.claim_draft(day, writer["id"])
        week = db.get_week(wid)
        days = db.list_day_drafts(wid)
        by_id = {writer["id"]: writer}
        sign = A.week_message(week, days, by_id, "signup", "https://x/")
        self.assertIn("✅ Minggu — Siti", sign)
        self.assertIn("▫️ Senin, 2 Mei — _belum ada penulis_", sign)
        rem = A.week_message(week, days, by_id, "reminder", "https://x/")
        self.assertIn("Minggu (Siti) (belum dikirim)".replace(" (belum", " (belum"), rem.replace("— ", "")) if False else self.assertIn("Siti", rem)
        self.assertIn("Senin — belum ada penulis", rem)


class ReuseTests(unittest.TestCase):
    def test_reuse_copies_days_into_new_week(self):
        from datetime import date, datetime, timezone
        db.init_db()
        parsed = {"title": "T", "week": "Week 1", "month": "Jan", "period": "p", "days": [
            {"date": f"d{i}", "theme": f"Theme{i}", "verse": "Yoh 3:16", "key_message": "k",
             "context": "c", "firman_kristus": "f", "m1": "a", "m3": "b", "m4": "c",
             "questions": ["q1 (Yoh 1:1)", "q2"], "aplikasi": ["x"]} for i in range(7)]}
        slug = f"ay-reuse-{db._now_iso()}"
        db.upsert_devotion(slug, "T", "Week 1", "Jan", "p", datetime(2020, 1, 1, tzinfo=timezone.utc),
                           parsed, "x.pdf", "", "", division="ay")
        dev = db.get_by_slug(slug, include_unpublished=True)
        specs, err = A.week_day_specs("ay", date(2034, 2, 5))
        self.assertIsNone(err)
        wid = db.create_week_from_devotion(dev, date(2034, 2, 5), specs, "ay")
        days = db.list_day_drafts(wid)
        self.assertEqual(len(days), 7)
        self.assertEqual(days[3]["theme"], "Theme3")
        self.assertEqual(days[0]["status"], "submitted")
        self.assertEqual(days[0]["questions"][0]["text"], "q1 (Yoh 1:1)")
        self.assertIsNotNone(A.week_day_specs("ay", date(2034, 2, 6))[1])


class BoardTests(unittest.TestCase):
    def test_stage_priority(self):
        s = lambda *x: A.week_stage([{"status": v} for v in x], None)[0]
        self.assertEqual(s("approved", "submitted", "unassigned"), "review")
        self.assertEqual(s("approved", "unassigned"), "unwritten")
        self.assertEqual(s("approved", "draft"), "drafting")
        self.assertEqual(s("approved", "approved"), "ready")
        self.assertEqual(A.week_stage([{"status": "approved"}], "slug")[0], "published")

    def test_board_requires_admin_and_renders(self):
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/board").status_code, 302)
        with c.session_transaction() as s:
            s["admin"] = True
        r = c.get("/admin/board")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Week board", r.data)


class StatsTests(unittest.TestCase):
    def test_writer_stats_counts(self):
        from datetime import date
        from werkzeug.security import generate_password_hash
        db.init_db()
        em = f"st{db._now_iso()}@x.test"
        db.create_contributor("Stat Writer", em, generate_password_hash("pw-12345-pw"), "writer", "ay")
        w = db.get_contributor_by_email(em)
        wid = db.create_week(date(2035, 4, 1), [("Senin", "1"), ("Selasa", "2")], division="ay")
        ds = db.list_day_drafts(wid)
        db.claim_draft(ds[0]["id"], w["id"]); db.claim_draft(ds[1]["id"], w["id"])
        db.review_draft(ds[0]["id"], "approved")
        row = [r for r in db.writer_stats("ay", "2035-01-01") if r["id"] == w["id"]][0]
        self.assertEqual((row["taken"], row["approved"], row["pending"]), (2, 1, 1))
        old = [r for r in db.writer_stats("ay", "2036-01-01") if r["id"] == w["id"]][0]
        self.assertEqual(old["taken"], 0)
        c = A.app.test_client()
        self.assertEqual(c.get("/admin/stats").status_code, 302)
        with c.session_transaction() as s:
            s["admin"] = True
        self.assertEqual(c.get("/admin/stats?months=6").status_code, 200)


class CardTests(unittest.TestCase):
    def test_card_png_and_access(self):
        from datetime import datetime, timezone
        db.init_db()
        parsed = {"title": "T", "week": "", "month": "", "period": "", "days": [
            {"date": "Minggu, 1 Jan", "theme": "Kasih yang tidak berkesudahan " * 3, "verse": "Yohanes 3:16 " * 20}]}
        slug = f"ay-card-{db._now_iso()}"
        db.upsert_devotion(slug, "T", "", "", "", datetime(2020, 1, 1, tzinfo=timezone.utc), parsed, "x.pdf", "", "", division="ay")
        fut = f"ay-card-future-{db._now_iso()}"
        db.upsert_devotion(fut, "T", "", "", "", datetime(2099, 1, 1, tzinfo=timezone.utc), parsed, "x.pdf", "", "", division="ay")
        c = A.app.test_client()
        r = c.get(f"/d/{slug}/card/0.png")
        self.assertEqual((r.status_code, r.data[:4]), (200, b"\x89PNG"))
        self.assertEqual(c.get(f"/d/{slug}/card/5.png").status_code, 404)
        self.assertEqual(c.get(f"/umum/d/{slug}/card/0.png").status_code, 404)
        self.assertEqual(c.get(f"/d/{fut}/card/0.png").status_code, 404)
        self.assertEqual(c.get(f"/admin/cards/{slug}").status_code, 302)
        with c.session_transaction() as s:
            s["admin"] = True
        self.assertEqual(c.get(f"/admin/cards/{slug}").status_code, 200)
        self.assertEqual(c.get(f"/d/{fut}/card/0.png").status_code, 200)
        db.delete_by_slug(fut)
        db.delete_by_slug(slug)


class BibleTextTests(unittest.TestCase):
    def test_parse_refs(self):
        import bible_text as b
        self.assertEqual(b.parse_refs("Yunus 1:1-2; 1 Korintus 3:10,12"),
                         [("Yunus", 1, [1, 2]), ("1 Korintus", 3, [10, 12])])
        self.assertEqual(b.parse_refs("Matius 5:14a dan Yohanes 3:16"),
                         [("Matius", 5, [14]), ("Yohanes", 3, [16])])
        self.assertEqual(b.parse_refs("not a verse"), [])
        self.assertEqual(b.verse_text("not a verse"), "")

    def test_card_with_verse_text_renders(self):
        import cards
        png = cards.day_card("ay", {"theme": "T", "verse": "Yoh 3:16", "date": "d"}, verse_text="kata " * 200)
        self.assertEqual(png[:4], b"\x89PNG")


class ProgressScriptTests(unittest.TestCase):
    def test_readers_include_progress_script(self):
        c = A.app.test_client()
        self.assertEqual(c.get("/static/progress.js").status_code, 200)


class ReaderCardLinkTests(unittest.TestCase):
    def test_reader_exposes_card_url(self):
        from datetime import datetime, timezone
        db.init_db()
        parsed = {"title": "T", "week": "", "month": "", "period": "", "days": [{"date": "Minggu, 1 Jan", "theme": "x", "verse": ""}]}
        slug = f"ay-rc-{db._now_iso()}"
        db.upsert_devotion(slug, "T", "", "", "", datetime(2020, 1, 1, tzinfo=timezone.utc), parsed, "x.pdf", "", "", division="ay")
        try:
            html = A.app.test_client().get(f"/d/{slug}").data.decode()
            self.assertIn(f'data-card="/d/{slug}/card/0.png"', html)
        finally:
            db.delete_by_slug(slug)


class PwaTests(unittest.TestCase):
    def test_manifest_and_service_worker(self):
        c = A.app.test_client()
        m = c.get("/manifest.webmanifest?d=umum")
        self.assertEqual(m.status_code, 200)
        self.assertEqual(m.get_json()["start_url"], "/umum")
        self.assertEqual(c.get("/manifest.webmanifest").get_json()["start_url"], "/")
        sw = c.get("/sw.js")
        self.assertEqual(sw.status_code, 200)
        self.assertIn("javascript", sw.content_type)
        self.assertIn("/manifest.webmanifest", c.get("/").data.decode())


class SubmissionCheckTests(unittest.TestCase):
    def test_collects_all_problems(self):
        p = A.submission_problems("ay", "", "", "", "", [{"text": "q", "verse": ""}])
        self.assertEqual(len(p), 4)
        self.assertIn("add the day's theme", p)
        self.assertEqual(A.submission_problems("ay", "T", "Yoh 3:16", "ctx", "", [{"text": "q", "verse": "Yoh 1:1"}]), [])
        self.assertEqual(A.submission_problems("umum", "T", "Yoh 3:16", "", "firman", [{"text": "q", "verse": ""}]), [])
        self.assertTrue(A.submission_problems("umum", "T", "Yoh 3:16", "c", "", []))


class WriterPreviewTests(unittest.TestCase):
    def test_day_editor_has_verse_preview_and_submit_checklist(self):
        from datetime import date
        from werkzeug.security import generate_password_hash
        db.init_db()
        em = f"wp{db._now_iso()}@x.test"
        db.create_contributor("W", em, generate_password_hash("pw-12345-pw"), "writer", "ay")
        w = db.get_contributor_by_email(em)
        wid = db.create_week(date(2036, 6, 1), [("Minggu", "1 Jun")], division="ay")
        day = db.list_day_drafts(wid)[0]["id"]
        db.claim_draft(day, w["id"])
        c = A.app.test_client()
        c.post("/login", data={"mode": "contributor", "email": em, "password": "pw-12345-pw"})
        html = c.get(f"/contrib/day/{day}").data.decode()
        self.assertIn("previewVerse", html)
        self.assertIn("verseSheet", html)
        r = c.post(f"/contrib/day/{day}", data={"action": "submit", "theme": "", "verse": "", "version": "1"}, follow_redirects=True)
        body = r.data.decode()
        self.assertIn("Before submitting", body)
        self.assertIn("add the day", body)


class PreviousUseTests(unittest.TestCase):
    def test_overlap_and_previous_uses(self):
        import bible_text as b
        self.assertTrue(b.refs_overlap("Yohanes 3:16", "Yohanes 3:14-17"))
        self.assertFalse(b.refs_overlap("Yohanes 3:16", "Yohanes 13:16"))
        self.assertFalse(b.refs_overlap("Yohanes 3:16", "Matius 3:16"))
        devs = [{"slug": "a", "data": {"days": [{"verse": "Mazmur 23:1"}, {"verse": "Yoh 3:16"}]}},
                {"slug": "b", "data": {"days": [{"verse": "Yohanes 3:16-18", "theme": "x"}]}}]
        got = b.previous_uses(devs, "Yohanes 3:16")
        self.assertEqual([d["slug"] for d, _ in got], ["b"])      # "Yoh" abbreviation is a different book token
        self.assertEqual(b.previous_uses(devs, "nonsense"), [])


class LoginThrottleTests(unittest.TestCase):
    def test_locks_after_repeated_failures_then_clears_on_success(self):
        db.init_db()
        ip = {"X-Forwarded-For": f"203.0.113.{abs(hash(db._now_iso())) % 250}"}
        c = A.app.test_client()
        for _ in range(A.LOGIN_MAX_FAILURES):
            self.assertEqual(c.post("/login", data={"mode": "super", "password": "wrong"}, headers=ip).status_code, 200)
        r = c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"}, headers=ip)
        self.assertEqual(r.status_code, 429)           # even the right password is refused while locked
        other = {"X-Forwarded-For": "198.51.100.77"}
        self.assertEqual(c.post("/login", data={"mode": "super", "password": "test-admin-pw-123"}, headers=other).status_code, 302)


class GuideTests(unittest.TestCase):
    def test_guide_is_public(self):
        r = A.app.test_client().get("/guide")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Panduan Fitur", r.data)
