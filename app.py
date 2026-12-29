import json
import hashlib
import os
import io
import re
import hmac
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from zoneinfo import ZoneInfo

from markupsafe import Markup, escape

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, g, send_file, send_from_directory, abort, flash, jsonify, make_response,
)
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import RequestEntityTooLarge

from parser import parse_txt_file, parse_docx_paragraphs as parse_ay_docx_paragraphs
from parser_umum import parse_docx_file
import pdfgen
from pdfgen import build_pdf
import render
import templates_default
from content import (
    make_slug, make_slug_umum, extract_title, parse_id_date,
    DAY_NAMES_ID, format_id_date, format_period, ID_MONTHS_NAME, parse_theme_lines,
)
from docx_utils import extract_docx_paragraphs
import db
from storage import store, key_for

# Secrets come from the environment (set them in the WSGI file on PythonAnywhere).
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SECRET_KEY = os.environ.get("SECRET_KEY", "")

# Refuse to start with missing or known-default secrets, so an insecure config
# can never reach production. For local dev just pass non-default values, e.g.
#   ADMIN_PASSWORD=test123 SECRET_KEY=dev-only python app.py
_INSECURE = {"", "changeme", "dev-secret-change-me"}
if ADMIN_PASSWORD in _INSECURE or SECRET_KEY in _INSECURE:
    raise RuntimeError(
        "Refusing to start: set ADMIN_PASSWORD and SECRET_KEY to non-default "
        "values (see DEPLOY.md). Generate a key with: "
        "python3 -c \"import secrets; print(secrets.token_hex(32))\""
    )

app = Flask(__name__)
app.secret_key = SECRET_KEY
# Reject oversized multipart requests before they are written to disk. This
# can be raised with DEVO_MAX_UPLOAD_MB for deployments that need a larger cap.
app.config["MAX_CONTENT_LENGTH"] = int(os.environ.get("DEVO_MAX_UPLOAD_MB", "20")) * 1024 * 1024

# Publish times are entered in this timezone, stored/compared in UTC.
LOCAL_TZ = ZoneInfo(os.environ.get("DEVO_TZ", "Asia/Jakarta"))

FIXED_BG = "static/bg.png"            # bundled default later-pages background
BG_KEY = "bg.png"                     # admin-uploaded override, stored via `store`
UPLOAD_EXTENSIONS = {"document": {".txt", ".docx"}, "docx": {".docx"}, "image": {".png", ".jpg", ".jpeg"}}
# Salt for the anonymous visitor token used by the visit analytics.
ANALYTICS_SALT = os.environ.get("DEVO_ANALYTICS_SALT", SECRET_KEY)


# ---------------------------------------------------------------- helpers
def require_admin(view):
    """Super-admin only: contributor account management."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login", mode="super", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def require_content_admin(division):
    """Super-admin or the lead for a division's generator and content."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if can_manage_division(division):
                return view(*args, **kwargs)
            if current_contributor():
                abort(403)
            return redirect(url_for("login", next=request.path))
        return wrapper
    return decorator


def require_contributor(view):
    """Any signed-in contributor (writer or lead)."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        contributor = current_contributor()
        if not contributor:
            clear_contributor_session()
            return redirect(url_for("login", next=request.path))
        # Roles and divisions are account data, not permanent properties of a
        # browser cookie. This also applies an admin's account changes without
        # requiring every contributor to sign out and back in.
        session["contrib_role"] = contributor["role"]
        session["contrib_division"] = contributor["division"]
        return view(*args, **kwargs)
    return wrapper


def require_lead(view):
    """Lead contributor, or — only when no contributor is logged in at all —
    the super-admin stepping in directly. A logged-in contributor's own role
    always governs, even if this browser also happens to hold an admin
    session (e.g. the same person used /admin earlier): a writer must never
    get lead access just because an old admin cookie is still set."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        contributor = current_contributor()
        if contributor:
            session["contrib_role"] = contributor["role"]
            session["contrib_division"] = contributor["division"]
            if contributor["role"] == "lead":
                return view(*args, **kwargs)
            abort(403)
        if session.get("contrib_id"):
            clear_contributor_session()
        if session.get("admin"):
            return view(*args, **kwargs)
        return redirect(url_for("login", next=request.path))
    return wrapper


def current_contributor():
    cid = session.get("contrib_id")
    return db.get_contributor(cid) if cid else None


def clear_contributor_session():
    for key in ("contrib_id", "contrib_role", "contrib_division"):
        session.pop(key, None)


def can_manage_division(division):
    """Whether this request may lead a collaborative week in *division*."""
    contributor = current_contributor()
    if contributor:
        return contributor["role"] == "lead" and contributor["division"] == division
    return bool(session.get("admin"))


def safe_next_url(value, fallback):
    """Only redirect to an internal path; never reflect an external URL."""
    if value:
        parsed = urlsplit(value)
        if not parsed.scheme and not parsed.netloc and value.startswith("/") and not value.startswith("//"):
            return value
    return fallback


def valid_email(value):
    return bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))


def uploaded_file(field, kind, required=True):
    """Return a validated upload or None after a user-facing form error."""
    file = request.files.get(field)
    if not file or not file.filename:
        if required:
            flash(f"Choose a {kind} file first.")
        return None
    suffix = os.path.splitext(secure_filename(file.filename).lower())[1]
    if suffix not in UPLOAD_EXTENSIONS[kind]:
        allowed = ", ".join(sorted(UPLOAD_EXTENSIONS[kind]))
        flash(f"Invalid file type. Choose one of: {allowed}.")
        return None
    return file


def parse_publish_at(value, fallback=None):
    """Parse a local HTML datetime value without letting malformed input 500."""
    if not value:
        return fallback or datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(value).replace(tzinfo=LOCAL_TZ)
    except ValueError:
        return None


def save_pdf_atomically(buffer, key):
    """Store a PDF under `key`; the backend never exposes a half-written file."""
    store.put_bytes(key, buffer.getvalue(), "application/pdf")


def pdf_key(slug):
    return f"pdfs/{slug}.pdf"


def save_upload(file, key):
    """Persist an uploaded image/file under `key` and return the key."""
    store.put_bytes(key, file.read(), file.mimetype)
    return key


@contextmanager
def temp_upload(file):
    """Save an upload to a throwaway local file, for parsers that need a path."""
    directory = tempfile.mkdtemp(prefix="devo-upload-")
    path = os.path.join(directory, secure_filename(file.filename))
    try:
        file.save(path)
        yield path
    finally:
        shutil.rmtree(directory, ignore_errors=True)


@contextmanager
def local_asset(key, default):
    """A readable local path for a stored asset, or `default` when there is none."""
    if key and store.exists(key):
        with store.local_copy(key) as path:
            yield path
    else:
        yield default


@contextmanager
def current_bg():
    """Active content-page background: the admin-uploaded one if present,
    else the bundled default. Yields a local file path."""
    with local_asset(BG_KEY, os.path.join(BASE_DIR, FIXED_BG)) as path:
        yield path


@contextmanager
def bg_for(data):
    """Page background for one devotion: its own `page_bg` upload if it has one,
    else the shared content-page background."""
    key = key_for((data or {}).get("page_bg"))
    if key and store.exists(key):
        with local_asset(key, os.path.join(BASE_DIR, FIXED_BG)) as path:
            yield path
    else:
        with current_bg() as path:
            yield path


def serve_stored(key, **kwargs):
    """Send a stored file, or 404 when it is missing."""
    try:
        data = store.get_bytes(key) if key else None
    except Exception:
        data = None
    if data is None:
        abort(404)
    kwargs.setdefault("mimetype", store.content_type(key))
    return send_file(io.BytesIO(data), **kwargs)


@app.context_processor
def template_permissions():
    return {"is_super_admin": bool(session.get("admin"))}


@app.errorhandler(RequestEntityTooLarge)
def upload_too_large(error):
    return render_template("error.html", code=413, message="The upload is too large. Choose files totalling less than the configured upload limit."), 413


@app.errorhandler(403)
def forbidden(error):
    return render_template("error.html", code=403, message="You do not have permission to open this page."), 403


@app.errorhandler(404)
def not_found(error):
    return render_template("error.html", code=404, message="This page or file is unavailable."), 404


@app.errorhandler(500)
def server_error(error):
    app.logger.exception("Unhandled application error", exc_info=error)
    return render_template("error.html", code=500, message="Something went wrong. Please try again; if it continues, contact an administrator."), 500


def to_local(iso_utc):
    """UTC ISO string -> aware datetime in LOCAL_TZ for display."""
    return datetime.fromisoformat(iso_utc).astimezone(LOCAL_TZ)


def _delete_file(key):
    """Remove a stored file (no error if it is already gone)."""
    store.delete(key_for(key))


def regenerate_all_pdfs():
    """Re-render every devotion's PDF with the current background. Returns count."""
    count = 0
    default_cover = os.path.join(BASE_DIR, FIXED_BG)
    for dev in db.list_all():
        key = key_for(dev["pdf_path"]) or pdf_key(dev["slug"])
        with local_asset(key_for(dev["image_path"]), default_cover) as cover, bg_for(dev["data"]) as bg:
            buffer, _ = build_pdf("ay", dev["data"], cover, bg)
        save_pdf_atomically(buffer, key)
        count += 1
    return count


def is_published(dev):
    return datetime.fromisoformat(dev["publish_at"]) <= datetime.now(timezone.utc)


def active_day_index(dev):
    """Index of the day matching today (WIB); 0 if today isn't in this week."""
    today = datetime.now(LOCAL_TZ).date()
    for i, day in enumerate(dev["data"]["days"]):
        if parse_id_date(day.get("date")) == today:
            return i
    return 0


def pick_current(published):
    """From published devotions (already sorted newest week first), pick the one
    whose week contains today (WIB); otherwise the most recent week."""
    today = datetime.now(LOCAL_TZ).date()
    for dev in published:
        days = dev["data"]["days"]
        start = parse_id_date(days[0].get("date")) if days else None
        end = parse_id_date(days[-1].get("date")) if days else None
        if start and end and start <= today <= end:
            return dev
    return published[0] if published else None


app.jinja_env.globals.update(to_local=to_local, is_published=is_published)


# The devotion text carries reportlab-style inline markup (<b>, <i>, …) that the
# PDF renders. Escape everything, then re-allow only a small whitelist of inline
# formatting tags so the web view shows bold/italic without opening an XSS hole.
_ALLOWED_MARKUP = re.compile(
    r"&lt;(/?)(br|strong|em|b|i|u)\s*(/?)&gt;", re.IGNORECASE
)


@app.template_filter("markup")
def markup_filter(text):
    out = _ALLOWED_MARKUP.sub(
        lambda m: "<%s%s%s>" % (m.group(1), m.group(2).lower(), m.group(3)),
        str(escape(text or "")),
    )
    return Markup(out)


# ------------------------------------------------------- brand assets
BASE_DIR = os.path.dirname(os.path.abspath(__file__))


@app.route("/assets/icons/<path:name>")
def asset_icon(name):
    return send_from_directory(os.path.join(BASE_DIR, "icons"), name)


@app.route("/assets/fonts/<path:name>")
def asset_font(name):
    return send_from_directory(os.path.join(BASE_DIR, "fonts"), name)


# ---------------------------------------------------------------- reader
@app.route("/")
def index():
    published = db.list_published()
    dev = pick_current(published)
    if not dev:
        return render_template("empty.html")
    return render_template(
        "reader.html", dev=dev, archive=published, is_latest=True,
        active_index=active_day_index(dev),
    )


@app.route("/d/<slug>")
def devotion(slug):
    # The AY lead and super-admin can preview scheduled devotions.
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if not dev or dev["division"] != "ay" or (not is_published(dev) and not can_manage_division("ay")):
        abort(404)
    return render_template(
        "reader.html", dev=dev, archive=db.list_published(), is_latest=False,
        active_index=active_day_index(dev),
    )


def _card_response(dev, index, division):
    days = dev["data"].get("days") or []
    if dev["division"] != division or not (0 <= index < len(days)):
        abort(404)
    if not is_published(dev) and not can_manage_division(division):
        abort(404)
    import cards
    import bible_text
    verse = (days[index].get("verse") or "").strip()
    text = "" if request.args.get("ref") or not verse else bible_text.verse_text(verse)
    resp = make_response(cards.day_card(division, days[index], verse_text=text))
    resp.headers["Content-Type"] = "image/png"
    resp.headers["Cache-Control"] = "public, max-age=300"
    if request.args.get("dl"):
        resp.headers["Content-Disposition"] = f'attachment; filename="{dev["slug"]}-{index + 1}.png"'
    return resp


@app.route("/d/<slug>/card/<int:index>.png")
def card_ay(slug, index):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if not dev:
        abort(404)
    return _card_response(dev, index, "ay")


@app.route("/umum/d/<slug>/card/<int:index>.png")
def card_umum(slug, index):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if not dev:
        abort(404)
    return _card_response(dev, index, "umum")


@app.route("/admin/cards/<slug>")
def admin_cards(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev:
        abort(404)
    if not can_manage_division(dev["division"]):
        return redirect(url_for("login", mode="super", next=request.path))
    return render_template("admin_cards.html", dev=dev, days=dev["data"].get("days") or [],
                           endpoint="card_ay" if dev["division"] == "ay" else "card_umum")


@app.route("/guide")
def guide():
    return render_template("guide.html")


@app.route("/manifest.webmanifest")
def web_manifest():
    """Lets readers install the site to their home screen."""
    umum = request.args.get("d") == "umum"
    body = {
        "name": "Meditasi Firman" if umum else "AbbaYouth Devotion",
        "short_name": "Meditasi" if umum else "AY Devo",
        "start_url": "/umum" if umum else "/",
        "scope": "/", "display": "standalone",
        "background_color": "#2B3A2F" if umum else "#1F2A44",
        "theme_color": "#2B3A2F" if umum else "#1F2A44",
        "icons": [{"src": url_for("static", filename="favicon.png"), "sizes": "192x192", "type": "image/png"}],
    }
    resp = make_response(json.dumps(body))
    resp.headers["Content-Type"] = "application/manifest+json"
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


@app.route("/sw.js")
def service_worker():
    """Network-first with an offline fallback to pages the reader already opened."""
    js = """
const CACHE = 'devo-v1';
self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim())));
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET' || u.origin !== location.origin) return;
  if (/^\\/(admin|contrib|login|logout|healthz)/.test(u.pathname) || u.pathname.endsWith('.pdf') || u.pathname.includes('/card/')) return;
  e.respondWith(fetch(r).then(res => {
    if (res.ok) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(r, copy)); }
    return res;
  }).catch(() => caches.match(r).then(hit => hit || (r.mode === 'navigate' ? caches.match('/') : Response.error()))));
});
"""
    resp = make_response(js)
    resp.headers["Content-Type"] = "application/javascript"
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/archive")
def archive():
    q = request.args.get("q", "").strip()[:100]
    return render_template("archive.html", results=db.search_devotions(db.list_published(), q), q=q)


@app.route("/d/<slug>/hero")
def devotion_hero(slug):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if (not dev or dev["division"] != "ay" or not dev.get("hero_path")
            or (not is_published(dev) and not can_manage_division("ay"))):
        abort(404)
    return serve_stored(key_for(dev["hero_path"]))


@app.route("/d/<slug>/pdf")
def devotion_pdf(slug):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if (not dev or dev["division"] != "ay" or not dev.get("pdf_path")
            or (not is_published(dev) and not can_manage_division("ay"))):
        abort(404)
    return serve_stored(key_for(dev["pdf_path"]), mimetype="application/pdf")


# ---------------------------------------------------------------- reader (Umum)
@app.route("/umum")
def index_umum():
    published = db.list_published(division="umum")
    dev = pick_current(published)
    if not dev:
        return render_template("empty_umum.html")
    return render_template(
        "reader_umum.html", dev=dev, archive=published, is_latest=True,
        active_index=active_day_index(dev),
    )


@app.route("/umum/d/<slug>")
def devotion_umum(slug):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if not dev or dev["division"] != "umum" or (not is_published(dev) and not can_manage_division("umum")):
        abort(404)
    return render_template(
        "reader_umum.html", dev=dev, archive=db.list_published(division="umum"),
        is_latest=False, active_index=active_day_index(dev),
    )


@app.route("/umum/archive")
def archive_umum():
    q = request.args.get("q", "").strip()[:100]
    return render_template("archive_umum.html", results=db.search_devotions(db.list_published(division="umum"), q), q=q)


@app.route("/umum/d/<slug>/pdf")
def devotion_umum_pdf(slug):
    dev = db.get_by_slug(slug, include_unpublished=bool(session.get("admin") or current_contributor()))
    if not dev or dev["division"] != "umum" or not dev.get("pdf_path"):
        abort(404)
    if not is_published(dev) and not can_manage_division("umum"):
        abort(404)
    return serve_stored(key_for(dev["pdf_path"]), mimetype="application/pdf")


# ---------------------------------------------------------------- authentication
@app.route("/login", methods=["GET", "POST"])
def login():
    mode = request.form.get("mode") or request.args.get("mode", "contributor")
    if mode not in ("contributor", "super"):
        mode = "contributor"
    if request.method == "POST":
        password = request.form.get("password", "")
        throttle = login_token()
        window = (datetime.now(timezone.utc) - timedelta(minutes=LOGIN_WINDOW_MIN)).isoformat()
        if db.recent_login_failures(throttle, window) >= LOGIN_MAX_FAILURES:
            flash(f"Too many failed attempts. Try again in {LOGIN_WINDOW_MIN} minutes.")
            return render_template("login.html", mode=mode), 429
        if mode == "super" and hmac.compare_digest(password, ADMIN_PASSWORD):
            db.clear_login_failures(throttle)
            clear_contributor_session()
            session["admin"] = True
            return redirect(safe_next_url(request.form.get("next") or request.args.get("next"), url_for("admin")))
        if mode == "contributor":
            email = request.form.get("email", "").strip()
            contributor = db.get_contributor_by_email(email)
            if contributor and check_password_hash(contributor["password_hash"], password):
                db.clear_login_failures(throttle)
                session.pop("admin", None)
                session["contrib_id"] = contributor["id"]
                session["contrib_role"] = contributor["role"]
                session["contrib_division"] = contributor["division"]
                return redirect(safe_next_url(request.form.get("next") or request.args.get("next"), url_for("contrib_dashboard")))
        db.record_login_failure(throttle, (datetime.now(timezone.utc) - timedelta(days=1)).isoformat())
        flash("Wrong email or password." if mode == "contributor" else "Wrong password.")
    return render_template("login.html", mode=mode)


LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_MIN = 15


def login_token():
    """Per-client key for throttling logins (salted hash; the raw IP isn't stored)."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return "login:" + db.visitor_token(ANALYTICS_SALT, forwarded or request.remote_addr or "")


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    """Legacy bookmark; use the shared login page."""
    return redirect(url_for("login", mode="super", next=request.args.get("next", "")))


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin", None)
    return redirect(url_for("index"))


@app.route("/admin")
@require_content_admin("ay")
def admin():
    return render_template("admin.html", devotions=db.list_all())


@app.route("/admin/upload", methods=["POST"])
@require_content_admin("ay")
def admin_upload():
    txt_file = uploaded_file("txt", "document")
    pdf_cover = uploaded_file("pdf_cover", "image", required=False)
    web_hero = uploaded_file("web_hero", "image", required=False)
    page_bg = uploaded_file("page_bg", "image", required=False)
    if (not txt_file
            or (request.files.get("page_bg") and request.files["page_bg"].filename and not page_bg)
            or (request.files.get("pdf_cover") and request.files["pdf_cover"].filename and not pdf_cover)
            or (request.files.get("web_hero") and request.files["web_hero"].filename and not web_hero)):
        return redirect(url_for("admin"))
    publish_local = request.form.get("publish_at", "").strip()

    # The source document is only needed to parse; keep it in a temp file.
    try:
        with temp_upload(txt_file) as txt_path:
            # .docx: same field-label format, but bold/italic come from real Word
            # formatting instead of literal <b>/<i> tags.
            if txt_path.lower().endswith(".docx"):
                paragraphs = extract_docx_paragraphs(txt_path)
                parsed = parse_ay_docx_paragraphs(paragraphs)
                raw_text = "\n".join(p["plain"] for p in paragraphs)
            else:
                parsed = parse_txt_file(txt_path)
                with open(txt_path, encoding="utf-8-sig") as f:
                    raw_text = f.read()
    except (OSError, UnicodeError, ValueError, KeyError, IndexError):
        app.logger.exception("Could not parse AY upload")
        flash("Could not read that document. Check its format and try again.")
        return redirect(url_for("admin"))

    slug = make_slug(parsed["week"], parsed["month"])

    # Title: use the admin's override if given, else derive it from the text.
    title = request.form.get("title", "").strip()
    if not title:
        title = extract_title(raw_text)

    # PDF cover (mandatory) — the PDF's first-page background.
    image_path = None
    if pdf_cover and pdf_cover.filename:
        image_path = save_upload(pdf_cover, f"uploads/{slug}_cover_" + secure_filename(pdf_cover.filename))

    # Web hero banner (optional) — shown in the title box; text hero if absent.
    hero_path = None
    if web_hero and web_hero.filename:
        hero_path = save_upload(web_hero, f"uploads/{slug}_hero_" + secure_filename(web_hero.filename))

    # Optional page background just for this devotion (else the shared one).
    if page_bg and page_bg.filename:
        parsed["page_bg"] = save_upload(page_bg, f"uploads/{slug}_bg_" + secure_filename(page_bg.filename))

    pdf_path = pdf_key(slug)
    try:
        # Generate from parsed data and replace the live PDF only on success.
        with local_asset(image_path, os.path.join(BASE_DIR, FIXED_BG)) as cover_for_pdf, bg_for(parsed) as bg:
            pdf_buffer, _ = build_pdf("ay", parsed, cover_for_pdf, bg)
        save_pdf_atomically(pdf_buffer, pdf_path)
    except (OSError, ValueError):
        app.logger.exception("Could not generate AY PDF")
        flash("Could not generate the PDF. The existing published devotion was not changed.")
        return redirect(url_for("admin"))

    # Interpret the entered time as LOCAL_TZ; default to now if blank.
    publish_at = parse_publish_at(publish_local)
    if not publish_at:
        flash("Choose a valid publication date and time.")
        return redirect(url_for("admin"))

    db.upsert_devotion(
        slug=slug, title=title, week=parsed["week"], month=parsed["month"],
        period=parsed["period"], publish_at_utc=publish_at, parsed=parsed,
        pdf_path=pdf_path, image_path=image_path, hero_path=hero_path,
    )

    flash(f"Saved “{title or slug}” → publishes {to_local(publish_at.astimezone(timezone.utc).isoformat()):%d %b %Y, %H:%M} WIB")
    return redirect(url_for("admin"))


@app.route("/admin/edit/<slug>")
@require_content_admin("ay")
def admin_edit(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "ay":
        abort(404)
    publish_local = to_local(dev["publish_at"]).strftime("%Y-%m-%dT%H:%M")
    return render_template("admin_edit.html", dev=dev, publish_local=publish_local)


@app.route("/admin/edit/<slug>", methods=["POST"])
@require_content_admin("ay")
def admin_edit_save(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "ay":
        abort(404)

    parsed = dev["data"]
    image_path = key_for(dev["image_path"])
    hero_path = key_for(dev["hero_path"])
    week, month, period = dev["week"], dev["month"], dev["period"]
    regen_pdf = False

    # Replace devotion text -> re-parse + regenerate PDF (slug stays the same).
    txt_file = request.files.get("txt")
    if txt_file and txt_file.filename:
        with temp_upload(txt_file) as txt_path:  # only needed to parse
            if txt_path.lower().endswith(".docx"):
                parsed = parse_ay_docx_paragraphs(extract_docx_paragraphs(txt_path))
            else:
                parsed = parse_txt_file(txt_path)
        week, month, period = parsed["week"], parsed["month"], parsed["period"]
        if dev["data"].get("page_bg"):
            parsed["page_bg"] = dev["data"]["page_bg"]  # keep this devotion's own background
        regen_pdf = True

    # Replace / remove this devotion's own page background.
    bg_file = uploaded_file("page_bg", "image", required=False)
    if request.files.get("page_bg") and request.files["page_bg"].filename and not bg_file:
        return redirect(url_for("admin_edit", slug=slug))
    if bg_file:
        if parsed.get("page_bg"):
            _delete_file(parsed["page_bg"])
        parsed = dict(parsed, page_bg=save_upload(bg_file, f"uploads/{slug}_bg_" + secure_filename(bg_file.filename)))
        regen_pdf = True
    elif request.form.get("remove_page_bg") and parsed.get("page_bg"):
        _delete_file(parsed["page_bg"])
        parsed = {k: v for k, v in parsed.items() if k != "page_bg"}
        regen_pdf = True

    # Replace PDF cover -> regenerate PDF.
    cover_file = request.files.get("pdf_cover")
    if cover_file and cover_file.filename:
        if image_path:
            _delete_file(image_path)
        image_path = save_upload(cover_file, f"uploads/{slug}_cover_" + secure_filename(cover_file.filename))
        regen_pdf = True

    # Replace or remove the web banner.
    hero_file = request.files.get("web_hero")
    if hero_file and hero_file.filename:
        _delete_file(hero_path)
        hero_path = save_upload(hero_file, f"uploads/{slug}_hero_" + secure_filename(hero_file.filename))
    elif request.form.get("remove_hero"):
        _delete_file(hero_path)
        hero_path = None

    title = request.form.get("title", dev["title"]).strip()

    # Publish time (WIB); blank keeps the existing time.
    publish_local = request.form.get("publish_at", "").strip()
    publish_at = parse_publish_at(publish_local, datetime.fromisoformat(dev["publish_at"]))
    if not publish_at:
        flash("Choose a valid publication date and time.")
        return redirect(url_for("admin_edit", slug=slug))

    # Regenerate the PDF from canonical data only when text or cover changed.
    pdf_path = key_for(dev["pdf_path"]) or pdf_key(slug)
    if regen_pdf:
        try:
            with local_asset(image_path, os.path.join(BASE_DIR, FIXED_BG)) as cover_for_pdf, bg_for(parsed) as bg:
                buffer, _ = build_pdf("ay", parsed, cover_for_pdf, bg)
            save_pdf_atomically(buffer, pdf_path)
        except (OSError, ValueError):
            app.logger.exception("Could not regenerate AY PDF")
            flash("Could not regenerate the PDF. Your existing devotion was not changed.")
            return redirect(url_for("admin_edit", slug=slug))

    db.upsert_devotion(
        slug=slug, title=title, week=week, month=month, period=period,
        publish_at_utc=publish_at, parsed=parsed, pdf_path=pdf_path,
        image_path=image_path, hero_path=hero_path,
    )
    flash(f"Updated “{title or slug}”.")
    return redirect(url_for("admin"))


def announcement_text(dev, base_url):
    """Copy-paste WhatsApp message for a devotion week."""
    is_umum = dev["division"] == "umum"
    path = f"/umum/d/{dev['slug']}" if is_umum else f"/d/{dev['slug']}"
    days = (dev.get("data") or {}).get("days", [])
    lines = [f"*{'Meditasi Firman' if is_umum else 'AbbaYouth Devotion'}* — {dev.get('week') or ''} {dev.get('period') or ''}".replace("  ", " ").strip()]
    if dev.get("title"):
        lines.append(f"_{dev['title']}_")
    lines.append("")
    for day in days:
        theme = (day.get("theme") or "").strip()
        verse = (day.get("verse") or "").strip()
        bit = f"• {day.get('date', '').strip()}"
        if theme:
            bit += f": {theme}"
        if verse:
            bit += f" ({verse})"
        lines.append(bit)
    lines += ["", "Baca di sini:", base_url.rstrip("/") + path, "PDF:", base_url.rstrip("/") + path + "/pdf"]
    return "\n".join(lines)


@app.route("/admin/announce/<slug>")
def admin_announce(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev:
        abort(404)
    if not (session.get("admin") or can_manage_division(dev["division"])):
        return redirect(url_for("login", mode="super", next=request.path))
    resp = make_response(announcement_text(dev, request.url_root))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/admin/backup.json")
def admin_backup_json():
    """Data-only export (no files, no password hashes). For full backups with
    uploads, run scripts/backup.py — a web download can't carry them on Vercel's
    4.5 MB response limit."""
    if not session.get("admin"):
        return redirect(url_for("login", mode="super", next=request.path))
    payload = {"exported_at": datetime.now(timezone.utc).isoformat(), "devotions": [], "weeks": [], "templates": []}
    for division in ("ay", "umum"):
        for dev in db.list_all(division):
            payload["devotions"].append({k: dev.get(k) for k in
                ("slug", "division", "title", "week", "month", "period", "publish_at", "created_at", "data")})
        for week in db.list_weeks(division):
            week["days"] = db.list_day_drafts(week["id"])
            payload["weeks"].append(week)
    payload["templates"] = [dict(t, template=db.get_template(t["id"])["template"]) for t in db.list_templates()]
    resp = make_response(json.dumps(payload, ensure_ascii=False, indent=1, default=str))
    resp.headers["Content-Type"] = "application/json; charset=utf-8"
    resp.headers["Content-Disposition"] = "attachment; filename=devo-data-export.json"
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------------------------------------------ theme calendar
def _theme_division(value):
    return "umum" if value == "umum" else "ay"


def week_stage(days, published):
    """Single status label for a week, most urgent first."""
    st = [d["status"] for d in days]
    if published:
        return "published", "Published"
    if "submitted" in st:
        return "review", "In review"
    if "unassigned" in st:
        return "unwritten", "Needs writers"
    if any(s in ("draft", "changes_requested") for s in st):
        return "drafting", "Drafting"
    return "ready", "Ready to publish"


def board_rows():
    rows = []
    for division in ("ay", "umum"):
        for w in db.list_weeks(division)[:12]:
            days = db.list_day_drafts(w["id"])
            key, label = week_stage(days, w["published_slug"])
            rows.append({
                "week": w, "division": division, "stage": key, "label": label,
                "total": len(days), "approved": sum(d["status"] == "approved" for d in days),
                "submitted": sum(d["status"] == "submitted" for d in days),
                "unclaimed": sum(d["status"] == "unassigned" for d in days),
                "deadline": deadline_info(w),
            })
    order = {"review": 0, "unwritten": 1, "drafting": 2, "ready": 3, "published": 4}
    rows.sort(key=lambda r: (order[r["stage"]], r["week"]["start_date"]))
    return rows


@app.route("/admin/stats")
def admin_stats():
    """Who wrote how many days recently, per division."""
    if not session.get("admin"):
        return redirect(url_for("login", mode="super", next=request.path))
    try:
        months = max(1, min(24, int(request.args.get("months", 3))))
    except ValueError:
        months = 3
    since = (date.today() - timedelta(days=30 * months)).isoformat()
    return render_template("admin_stats.html", months=months,
                           stats={"AY": db.writer_stats("ay", since), "Umum": db.writer_stats("umum", since)})


@app.route("/admin/board")
def admin_board():
    """One screen for every week across AY and Umum, urgent first."""
    if not session.get("admin"):
        return redirect(url_for("login", mode="super", next=request.path))
    rows = board_rows()
    needs = sum(r["submitted"] for r in rows if r["stage"] != "published")
    return render_template("admin_board.html", rows=rows, needs_review=needs)


@app.route("/admin/themes", methods=["GET", "POST"])
def admin_themes():
    """Sermon/meditation themes per week, shown to writers and leads."""
    contributor = current_contributor()
    if not session.get("admin") and not (contributor and contributor["role"] == "lead"):
        return redirect(url_for("login", mode="super", next=request.path))
    division = _theme_division(request.values.get("division") or (contributor["division"] if contributor and not session.get("admin") else "ay"))
    if contributor and not session.get("admin") and contributor["division"] != division:
        abort(403)
    if request.method == "POST":
        action = request.form.get("action", "import")
        if action == "delete":
            db.delete_theme(division, request.form.get("week_start", ""))
        else:
            rows, errors = parse_theme_lines(request.form.get("lines", ""))
            for week_start, theme, notes in rows:
                db.set_theme(division, week_start, theme, notes)
            if rows:
                flash(f"Saved {len(rows)} theme{'s' if len(rows) != 1 else ''}.")
            for e in errors[:5]:
                flash(e)
        return redirect(url_for("admin_themes", division=division))
    return render_template("admin_themes.html", division=division, themes=db.list_themes(division))


@app.route("/admin/delete/<slug>", methods=["POST"])
@require_content_admin("ay")
def admin_delete(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "ay":
        abort(404)
    db.delete_by_slug(slug)
    flash(f"Deleted {slug}.")
    return redirect(url_for("admin"))


@app.route("/admin/download/<slug>")
@require_content_admin("ay")
def admin_download(slug):
    """Download the PDF with the proper 'Devotion AbbaYouth_<period>.pdf' name."""
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "ay" or not dev.get("pdf_path"):
        abort(404)
    return serve_stored(
        key_for(dev["pdf_path"]), mimetype="application/pdf", as_attachment=True,
        download_name=f"Devotion AbbaYouth_{dev['period']}.pdf",
    )


@app.route("/admin/background", methods=["POST"])
@require_content_admin("ay")
def admin_background():
    """Replace the content-page background. Affects FUTURE PDFs only; existing
    PDFs are kept as they are (use /admin/regenerate to update them)."""
    bg = uploaded_file("bg", "image")
    if not bg:
        return redirect(url_for("admin"))
    try:
        save_upload(bg, BG_KEY)
    except OSError:
        app.logger.exception("Could not save AY background")
        flash("Could not save that background image. Try again.")
        return redirect(url_for("admin"))
    flash("Background updated — new PDFs will use it. Existing PDFs are unchanged.")
    return redirect(url_for("admin"))


@app.route("/admin/regenerate", methods=["POST"])
@require_content_admin("ay")
def admin_regenerate():
    """Re-render every existing PDF with the current background (opt-in)."""
    n = regenerate_all_pdfs()
    flash(f"Regenerated {n} PDF(s) with the current background.")
    return redirect(url_for("admin"))


@app.route("/admin/background/current")
@require_content_admin("ay")
def admin_background_current():
    if store.exists(BG_KEY):
        return serve_stored(BG_KEY)
    return send_file(os.path.join(BASE_DIR, FIXED_BG))


# ------------------------------------------------------------ admin (Umum)
@app.route("/admin/umum")
@require_content_admin("umum")
def admin_umum():
    return render_template("admin_umum.html", devotions=db.list_all(division="umum"))


@app.route("/admin/umum/upload", methods=["POST"])
@require_content_admin("umum")
def admin_umum_upload():
    docx_file = uploaded_file("docx", "docx")
    pdf_cover = uploaded_file("pdf_cover", "image")
    if not docx_file or not pdf_cover:
        return redirect(url_for("admin_umum"))
    start_date_str = request.form.get("start_date", "").strip()
    publish_local = request.form.get("publish_at", "").strip()
    try:
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else None
    except ValueError:
        flash("Choose a valid week start date.")
        return redirect(url_for("admin_umum"))

    try:
        with temp_upload(docx_file) as docx_path:
            parsed = parse_docx_file(docx_path, start_date)
    except (OSError, ValueError, KeyError, IndexError):
        app.logger.exception("Could not parse Umum upload")
        flash("Could not read that document. Check its format and dates, then try again.")
        return redirect(url_for("admin_umum"))
    slug = make_slug_umum(date.fromisoformat(parsed["start_date"]))

    title = request.form.get("title", "").strip() or parsed["title"]

    image_path = f"uploads/{slug}_cover_" + secure_filename(pdf_cover.filename)
    pdf_path = pdf_key(slug)
    try:
        save_upload(pdf_cover, image_path)
        with local_asset(image_path, None) as cover_local:
            pdf_buffer, _ = build_pdf("umum", parsed, cover_local)
        save_pdf_atomically(pdf_buffer, pdf_path)
    except (OSError, ValueError):
        _delete_file(image_path)
        app.logger.exception("Could not generate Umum PDF")
        flash("Could not generate the PDF. No devotion was published.")
        return redirect(url_for("admin_umum"))

    publish_at = parse_publish_at(publish_local)
    if not publish_at:
        flash("Choose a valid publication date and time.")
        return redirect(url_for("admin_umum"))

    db.upsert_devotion(
        slug=slug, title=title, week=parsed["week"], month=parsed["month"],
        period=parsed["period"], publish_at_utc=publish_at, parsed=parsed,
        pdf_path=pdf_path, image_path=image_path, hero_path=None,
        division="umum",
    )

    flash(f"Saved “{title}” → publishes {to_local(publish_at.astimezone(timezone.utc).isoformat()):%d %b %Y, %H:%M} WIB")
    return redirect(url_for("admin_umum"))


@app.route("/admin/umum/edit/<slug>")
@require_content_admin("umum")
def admin_umum_edit(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "umum":
        abort(404)
    publish_local = to_local(dev["publish_at"]).strftime("%Y-%m-%dT%H:%M")
    return render_template("admin_edit_umum.html", dev=dev, publish_local=publish_local)


@app.route("/admin/umum/edit/<slug>", methods=["POST"])
@require_content_admin("umum")
def admin_umum_edit_save(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "umum":
        abort(404)

    parsed = dev["data"]
    image_path = key_for(dev["image_path"])
    week, month, period = dev["week"], dev["month"], dev["period"]
    regen_pdf = False

    # A replacement .docx without its own per-day dates needs a start date.
    start_date_str = request.form.get("start_date", "").strip()
    docx_file = request.files.get("docx")
    if docx_file and docx_file.filename:
        start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date() if start_date_str else None
        try:
            with temp_upload(docx_file) as docx_path:
                parsed = parse_docx_file(docx_path, start_date)
        except ValueError as e:
            flash(str(e))
            return redirect(url_for("admin_umum_edit", slug=slug))
        week, month, period = parsed["week"], parsed["month"], parsed["period"]
        regen_pdf = True

    cover_file = request.files.get("pdf_cover")
    if cover_file and cover_file.filename:
        if image_path:
            _delete_file(image_path)
        image_path = save_upload(cover_file, f"uploads/{slug}_cover_" + secure_filename(cover_file.filename))
        regen_pdf = True

    title = request.form.get("title", dev["title"]).strip()

    publish_local = request.form.get("publish_at", "").strip()
    publish_at = parse_publish_at(publish_local, datetime.fromisoformat(dev["publish_at"]))
    if not publish_at:
        flash("Choose a valid publication date and time.")
        return redirect(url_for("admin_umum_edit", slug=slug))

    pdf_path = key_for(dev["pdf_path"]) or pdf_key(slug)
    if regen_pdf:
        try:
            with local_asset(image_path, None) as cover_local:
                buffer, _ = build_pdf("umum", parsed, cover_local)
            save_pdf_atomically(buffer, pdf_path)
        except (OSError, ValueError):
            app.logger.exception("Could not regenerate Umum PDF")
            flash("Could not regenerate the PDF. Your existing devotion was not changed.")
            return redirect(url_for("admin_umum_edit", slug=slug))

    db.upsert_devotion(
        slug=slug, title=title, week=week, month=month, period=period,
        publish_at_utc=publish_at, parsed=parsed, pdf_path=pdf_path,
        image_path=image_path, hero_path=None, division="umum",
    )
    flash(f"Updated “{title or slug}”.")
    return redirect(url_for("admin_umum"))


@app.route("/admin/umum/delete/<slug>", methods=["POST"])
@require_content_admin("umum")
def admin_umum_delete(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "umum":
        abort(404)
    db.delete_by_slug(slug)
    flash(f"Deleted {slug}.")
    return redirect(url_for("admin_umum"))


@app.route("/admin/umum/download/<slug>")
@require_content_admin("umum")
def admin_umum_download(slug):
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev or dev["division"] != "umum" or not dev.get("pdf_path"):
        abort(404)
    return serve_stored(
        key_for(dev["pdf_path"]), mimetype="application/pdf", as_attachment=True,
        download_name=f"{dev['title']} - Umum - {dev['period']}.pdf",
    )


# ------------------------------------------------ contributors (writers/leads)
@app.route("/admin/contributors")
@require_admin
def admin_contributors():
    division = request.args.get("division", "umum")
    if division not in ("ay", "umum"):
        division = "umum"
    return render_template(
        "admin_contributors.html", contributors=db.list_contributors(division), division=division,
    )


# ------------------------------------------------------- visit analytics
_NOT_TRACKED = ("/static/", "/admin", "/contrib", "/favicon", "/healthz")


@app.after_request
def track_visit(response):
    """Record public page/PDF views without slowing the response.

    Runs in a background thread; any failure is swallowed so analytics can
    never break a page.  No IP address or query string is stored.
    """
    try:
        path = request.path
        if request.method != "GET" or path.startswith(_NOT_TRACKED) or response.status_code >= 500:
            return response
        forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        token = db.visitor_token(ANALYTICS_SALT, forwarded or request.remote_addr or "")
        started = getattr(g, "t0", None)
        ms = (time.perf_counter() - started) * 1000 if started else 0.0
        args = ("GET", path, response.status_code, ms, response.calculate_content_length() or 0, token)
        if os.environ.get("VERCEL"):
            # Serverless instances can be frozen once the response is sent, so a
            # background thread may never finish: record inside the request.
            _record_quietly(*args)
        else:
            threading.Thread(target=_record_quietly, args=args, daemon=True).start()
    except Exception:
        pass
    return response


@app.route("/healthz")
def healthz():
    """Cheap liveness check for uptime pingers (no database access)."""
    return "ok", 200, {"Content-Type": "text/plain", "Cache-Control": "no-store"}


@app.before_request
def _start_timer():
    g.t0 = time.perf_counter()


def _record_quietly(*args):
    try:
        db.record_access(*args)
    except Exception:
        pass


@app.route("/admin/analytics")
@require_admin
def admin_analytics():
    try:
        days = int(request.args.get("days", "30"))
    except ValueError:
        days = 30
    days = max(1, min(days, 365))
    analytics = db.access_analytics(days)
    # Charts run from oldest to newest, even though SQL returns the latest day first.
    analytics["daily"].reverse()
    peak = max((row["requests"] for row in analytics["daily"]), default=1)
    for row in analytics["daily"]:
        row["bar_width"] = max(3, round(row["requests"] * 100 / peak))
    return render_template(
        "admin_analytics.html", analytics=analytics, days=days,
    )


@app.route("/admin/contributors/add", methods=["POST"])
@require_admin
def admin_contributors_add():
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    role = request.form.get("role", "").strip()
    division = request.form.get("division", "").strip()
    password = request.form.get("password", "")
    if (not name or not valid_email(email) or role not in ("writer", "lead")
            or division not in ("ay", "umum") or len(password) < 10):
        flash("Fill in a name, valid email, role, division, and a password of at least 10 characters.")
        return redirect(url_for("admin_contributors", division=division or "umum"))
    if db.get_contributor_by_email(email):
        flash(f"{email} is already a contributor.")
        return redirect(url_for("admin_contributors", division=division))
    db.create_contributor(name, email, generate_password_hash(password), role, division)
    flash(f"Added {name} as a {division.upper()} {role}.")
    return redirect(url_for("admin_contributors", division=division))


@app.route("/admin/contributors/<int:contributor_id>/edit", methods=["POST"])
@require_admin
def admin_contributors_edit(contributor_id):
    contributor = db.get_contributor(contributor_id)
    if not contributor:
        abort(404)
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip()
    role = request.form.get("role", "").strip()
    division = request.form.get("division", "").strip()
    password = request.form.get("password", "")
    if (not name or not valid_email(email) or role not in ("writer", "lead")
            or division not in ("ay", "umum") or (password and len(password) < 10)):
        flash("Use a name, valid email, valid role and division. New passwords must have at least 10 characters.")
        return redirect(url_for("admin_contributors", division=contributor["division"]))
    password_hash = generate_password_hash(password) if password else None
    if not db.update_contributor(contributor_id, name, email, role, division, password_hash):
        flash(f"{email} is already a contributor.")
        return redirect(url_for("admin_contributors", division=contributor["division"]))
    flash(f"Updated {name}. Their next request will use the new role and division.")
    return redirect(url_for("admin_contributors", division=division))


@app.route("/admin/contributors/<int:contributor_id>/delete", methods=["POST"])
@require_admin
def admin_contributors_delete(contributor_id):
    contributor = db.get_contributor(contributor_id)
    db.delete_contributor(contributor_id)
    flash("Contributor removed.")
    return redirect(url_for("admin_contributors", division=contributor["division"] if contributor else "umum"))


@app.route("/contrib/login", methods=["GET", "POST"])
def contrib_login():
    """Legacy bookmark; use the shared login page."""
    return redirect(url_for("login", next=request.args.get("next", "")))


@app.route("/contrib/logout")
def contrib_logout():
    clear_contributor_session()
    return redirect(url_for("login"))


@app.route("/contrib")
@require_contributor
def contrib_dashboard():
    me = current_contributor()
    division = session.get("contrib_division", "umum")
    if session.get("contrib_role") == "lead":
        weeks = db.list_weeks(division)
        for w in weeks:
            w["days"] = db.list_day_drafts(w["id"])
            w["approved_count"] = sum(day["status"] == "approved" for day in w["days"])
            w["submitted_count"] = sum(day["status"] == "submitted" for day in w["days"])
            w["unclaimed_count"] = sum(day["status"] == "unassigned" for day in w["days"])
            w["in_progress_count"] = sum(
                day["status"] in ("draft", "changes_requested") for day in w["days"]
            )
            # Submission is the lead's most immediate review task. If there
            # is none, open the first unfinished day so drafts stay visible.
            w["next_day"] = next(
                (day for day in w["days"] if day["status"] == "submitted"),
                next((day for day in w["days"] if day["status"] != "approved"), None),
            )
        next_review_day = next(
            (week["next_day"] for week in weeks if week["submitted_count"]), None
        )
        return render_template(
            "contrib_lead.html", me=me, weeks=weeks, division=division,
            next_review_day=next_review_day,
            writers=[c for c in db.list_contributors(division) if c["role"] == "writer"],
        )
    days = db.list_assigned_drafts(me["id"])
    next_day = next(
        (day for day in days if day["status"] in ("changes_requested", "draft")),
        next((day for day in days if day["status"] == "submitted"), None),
    )
    return render_template(
        "contrib_writer.html", me=me, days=days, division=division, next_day=next_day,
        open_days=db.list_open_days(division),
        themes={d["week_start"]: db.get_theme_for(division, d["week_start"]) for d in db.list_open_days(division) + days},
    )


def week_day_specs(division, start_date):
    """(day_names, specs) for a new week, or (None, error message)."""
    if division == "ay":
        if start_date.weekday() != 6:
            return None, "AY weeks always start on a Sunday — pick a Sunday date."
        day_names = ["Minggu"] + DAY_NAMES_ID[:-1]
    else:
        if start_date.weekday() != 0:
            return None, "Umum weeks always start on a Monday — pick a Monday date."
        day_names = DAY_NAMES_ID
    return [(name, format_id_date(start_date + timedelta(days=i), name)) for i, name in enumerate(day_names)], None


@app.route("/admin/reuse/<slug>", methods=["GET", "POST"])
def admin_reuse(slug):
    """Start a new week from an old devotion (dates shifted, content copied)."""
    dev = db.get_by_slug(slug, include_unpublished=True)
    if not dev:
        abort(404)
    division = dev["division"]
    if not can_manage_division(division):
        return redirect(url_for("login", mode="super", next=request.path))
    target = 6 if division == "ay" else 0
    if request.method == "POST":
        try:
            start_date = datetime.strptime(request.form.get("start_date", ""), "%Y-%m-%d").date()
        except ValueError:
            flash("Pick a valid start date.")
            return redirect(url_for("admin_reuse", slug=slug))
        specs, error = week_day_specs(division, start_date)
        if error:
            flash(error)
            return redirect(url_for("admin_reuse", slug=slug))
        if any(w["start_date"] == start_date.isoformat() for w in db.list_weeks(division)):
            flash("There is already a week starting on that date.")
            return redirect(url_for("admin_reuse", slug=slug))
        week_id = db.create_week_from_devotion(dev, start_date, specs, division)
        db.set_week_deadline(week_id, default_deadline(start_date).isoformat())
        flash("New week created from the old devotion — review and approve each day, then publish.")
        return redirect(url_for("contrib_week", week_id=week_id))
    today = date.today()
    suggested = today + timedelta(days=(target - today.weekday()) % 7 or 7)
    return render_template("admin_reuse.html", dev=dev, suggested=suggested.isoformat(),
                           weekday="Sunday" if division == "ay" else "Monday")


@app.route("/contrib/weeks/new", methods=["POST"])
@require_lead
def contrib_week_new():
    division = session.get("contrib_division", "umum")
    start_str = request.form.get("start_date", "").strip()
    try:
        start_date = datetime.strptime(start_str, "%Y-%m-%d").date()
    except ValueError:
        flash("Pick a valid start date.")
        return redirect(url_for("contrib_dashboard"))
    day_specs, error = week_day_specs(division, start_date)
    if error:
        flash(error)
        return redirect(url_for("contrib_dashboard"))
    week_id = db.create_week(start_date, day_specs, division)
    db.set_week_deadline(week_id, default_deadline(start_date).isoformat())
    flash("New week created — writers can sign up for days. Default deadline: Saturday 10:00 WIB before the week (change it below).")
    return redirect(url_for("contrib_week", week_id=week_id))


@app.route("/contrib/weeks/<int:week_id>")
@require_lead
def contrib_week(week_id):
    week = db.get_week(week_id)
    if not week:
        abort(404)
    if not can_manage_division(week["division"]):
        abort(403)
    days = db.list_day_drafts(week_id)
    writers = [c for c in db.list_contributors(week["division"]) if c["role"] == "writer"]
    contributors_by_id = {c["id"]: c for c in db.list_contributors(week["division"])}
    return render_template(
        "contrib_week.html", week=week, days=days, writers=writers,
        contributors_by_id=contributors_by_id,
        week_theme=db.get_theme_for(week["division"], week["start_date"]),
    )


def deadline_info(week):
    """Template helper data for a week's deadline: local text + days/hours left."""
    iso = (week or {}).get("deadline")
    if not iso:
        return None
    due = datetime.fromisoformat(iso)
    left = due - datetime.now(timezone.utc)
    secs = int(left.total_seconds())
    if secs <= 0:
        label, late = "deadline passed", True
    else:
        d, rem = divmod(secs, 86400)
        h = rem // 3600
        label, late = (f"{d}d {h}h left" if d else f"{h}h left"), False
    return {"text": to_local(iso).strftime("%a %d %b, %H:%M") + " WIB", "label": label, "late": late}


@app.context_processor
def deadline_helpers():
    return {"deadline_info": deadline_info}


def default_deadline(start_date):
    """Writing deadline: the Saturday on/before the day before the week starts, 10:00 local."""
    d = start_date - timedelta(days=1)
    while d.weekday() != 5:
        d -= timedelta(days=1)
    local = datetime(d.year, d.month, d.day, 10, 0, tzinfo=LOCAL_TZ)
    return local.astimezone(timezone.utc)


def week_message(week, days, writers_by_id, kind, base_url):
    """Copy-paste WhatsApp text for a week: 'signup' invites volunteers for open
    days, 'reminder' chases days that are claimed but unfinished."""
    info = deadline_info(week)
    is_ay = week["division"] == "ay"
    title = "AbbaYouth Devotion" if is_ay else "Meditasi Firman"
    lines = []
    link = base_url.rstrip("/") + "/contrib"
    if kind == "signup":
        lines.append(f"*{title}* — penulis minggu {week['start_date']} 📝")
        lines.append("Yuk daftar hari yang mau kamu tulis:")
        lines.append("")
        for d in days:
            if d["status"] == "unassigned":
                lines.append(f"▫️ {d['day_name']}, {d['date_str']} — _belum ada penulis_")
            else:
                who = writers_by_id.get(d["assigned_to"], {}).get("name", "sudah diambil")
                lines.append(f"✅ {d['day_name']} — {who}")
        if info:
            lines += ["", f"Batas menulis: {info['text']}"]
        lines += ["", f"Daftar di sini: {link}"]
    else:
        pending = [d for d in days if d["status"] in ("draft", "changes_requested")]
        open_days = [d for d in days if d["status"] == "unassigned"]
        lines.append(f"*{title}* — pengingat minggu {week['start_date']} ⏰")
        if info:
            lines.append(f"Batas menulis: {info['text']} ({info['label']})")
        lines.append("")
        for d in pending:
            who = writers_by_id.get(d["assigned_to"], {}).get("name", "")
            lines.append(f"✍️ {d['day_name']} — {who} (belum dikirim)".replace(" — (", " ("))
        for d in open_days:
            lines.append(f"▫️ {d['day_name']} — belum ada penulis")
        if not pending and not open_days:
            lines.append("Semua hari sudah ditulis, terima kasih! 🙏")
        else:
            lines += ["", f"Kirim lewat: {link}"]
    return "\n".join(lines)


@app.route("/contrib/weeks/<int:week_id>/message/<kind>")
@require_lead
def contrib_week_message(week_id, kind):
    week = db.get_week(week_id)
    if not week or kind not in ("signup", "reminder"):
        abort(404)
    if not can_manage_division(week["division"]):
        abort(403)
    writers = {c["id"]: c for c in db.list_contributors(week["division"])}
    resp = make_response(week_message(week, db.list_day_drafts(week_id), writers, kind, request.url_root))
    resp.headers["Content-Type"] = "text/plain; charset=utf-8"
    resp.headers["Cache-Control"] = "no-store"
    return resp


def submission_problems(division, theme, verse, context, firman, questions):
    """Everything wrong with a day at once, so the writer fixes it in one go."""
    problems = []
    if not theme.strip():
        problems.append("add the day's theme")
    if not verse.strip():
        problems.append("choose the day's reference verse")
    if not context.strip() and not firman.strip():
        problems.append("write the Konteks or the Firman Kristus section")
    if not any(q["text"] for q in questions):
        problems.append("add at least one Pertanyaan")
    if division == "ay" and any(q["text"] and not q["verse"] for q in questions):
        problems.append("choose a reference verse for every Pertanyaan")
    return problems


@app.route("/contrib/day/<int:draft_id>/claim", methods=["POST"])
@require_contributor
def contrib_day_claim(draft_id):
    me = current_contributor()
    draft = db.get_day_draft(draft_id)
    week = db.get_week(draft["week_id"]) if draft else None
    if not week or week["published_slug"] or me["role"] != "writer" or week["division"] != me["division"]:
        abort(403)
    if db.claim_draft(draft_id, me["id"]):
        flash(f"You signed up for {draft['day_name']} {draft['date_str']}.")
        return redirect(url_for("contrib_day", draft_id=draft_id))
    flash("Someone else just took that day.")
    return redirect(url_for("contrib_dashboard"))


@app.route("/contrib/day/<int:draft_id>/release", methods=["POST"])
@require_contributor
def contrib_day_release(draft_id):
    me = current_contributor()
    if db.release_draft(draft_id, me["id"]):
        flash("Day released — others can sign up for it now.")
    else:
        flash("This day can't be released (it was already submitted or isn't yours).")
    return redirect(url_for("contrib_dashboard"))


@app.route("/contrib/weeks/<int:week_id>/deadline", methods=["POST"])
@require_lead
def contrib_week_deadline(week_id):
    week = db.get_week(week_id)
    if not week:
        abort(404)
    if not can_manage_division(week["division"]):
        abort(403)
    raw = request.form.get("deadline", "").strip()
    if not raw:
        db.set_week_deadline(week_id, None)
    else:
        try:
            local = datetime.fromisoformat(raw).replace(tzinfo=LOCAL_TZ)
        except ValueError:
            flash("That date isn't valid.")
            return redirect(url_for("contrib_week", week_id=week_id))
        db.set_week_deadline(week_id, local.astimezone(timezone.utc).isoformat())
    return redirect(url_for("contrib_week", week_id=week_id))


@app.route("/contrib/day/<int:draft_id>/assign", methods=["POST"])
@require_lead
def contrib_day_assign(draft_id):
    draft = db.get_day_draft(draft_id)
    if not draft:
        abort(404)
    week = db.get_week(draft["week_id"])
    if not week or not can_manage_division(week["division"]):
        abort(403)
    writer_id = request.form.get("writer_id", "").strip()
    writer = db.get_contributor(int(writer_id)) if writer_id.isdigit() else None
    if writer_id and (not writer or writer["role"] != "writer" or writer["division"] != week["division"]):
        flash("Choose a writer from this division.")
        return redirect(url_for("contrib_week", week_id=draft["week_id"]))
    db.assign_draft(draft_id, writer["id"] if writer else None)
    return redirect(url_for("contrib_week", week_id=draft["week_id"]))


@app.route("/contrib/verse-uses")
@require_contributor
def contrib_verse_uses():
    """Earlier published devotions (in the writer's own division) that used the same verse."""
    import bible_text
    division = session.get("contrib_division", "umum")
    hits = bible_text.previous_uses(db.list_published(division), request.args.get("verse", ""))
    prefix = "/d/" if division == "ay" else "/umum/d/"
    return jsonify(uses=[{"title": dev.get("title") or dev.get("period") or dev["slug"],
                          "date": day.get("date", ""), "theme": day.get("theme", ""),
                          "url": prefix + dev["slug"]} for dev, day in hits])


@app.route("/contrib/day/<int:draft_id>", methods=["GET", "POST"])
@require_contributor
def contrib_day(draft_id):
    draft = db.get_day_draft(draft_id)
    if not draft:
        abort(404)
    week = db.get_week(draft["week_id"])
    if not week:
        abort(404)
    division = week["division"]
    me = current_contributor()
    # A logged-in contributor's own role governs, even if this browser also
    # holds an admin session — never let a stale admin cookie grant a writer
    # lead controls (see require_lead for the same rule on other routes).
    is_lead = can_manage_division(division)
    is_owner = draft["assigned_to"] == (me["id"] if me else None)
    if not is_lead and not is_owner:
        abort(403)

    writer_can_edit = is_owner and draft["status"] in ("draft", "changes_requested")

    if request.method == "POST":
        action = request.form.get("action")

        if action in ("save", "submit", "lead_save", "autosave") and (writer_can_edit or is_lead):
            if action == "lead_save" and not is_lead:
                abort(403)
            if action == "autosave" and not writer_can_edit:
                abort(403)
            verse = request.form.get("verse", "").strip()

            # Pertanyaan needs its own chosen verse per question only for AY
            # ("Pertanyaan Perenungan Ayat"); Umum's Pertanyaan is plain text.
            if division == "ay":
                texts = request.form.getlist("q_text")
                verses = request.form.getlist("q_verse")
                questions = []
                for text, q_verse in zip(texts, verses):
                    text, q_verse = text.strip(), q_verse.strip()
                    if text or q_verse:
                        questions.append({"text": text, "verse": q_verse})
            else:
                questions = [
                    {"text": line.strip(), "verse": ""}
                    for line in request.form.get("questions_plain", "").splitlines()
                    if line.strip()
                ]
            aplikasi = [a.strip() for a in request.form.get("aplikasi", "").splitlines() if a.strip()]

            if action == "submit":
                problems = submission_problems(division, request.form.get("theme", ""), verse,
                                               request.form.get("context", ""),
                                               request.form.get("firman_kristus", ""), questions)
                if problems:
                    flash("Before submitting: " + "; ".join(problems) + ".")
                    return redirect(url_for("contrib_day", draft_id=draft_id))

            new_status = "submitted" if action == "submit" else draft["status"]
            if new_status == "unassigned":
                new_status = "draft"
            try:
                expected_version = int(request.form.get("version", ""))
            except ValueError:
                if action == "autosave":
                    return jsonify({"ok": False, "conflict": True}), 409
                flash("This draft has changed elsewhere. Reload it before saving.")
                return redirect(url_for("contrib_day", draft_id=draft_id))
            saved = db.save_draft_content(
                draft_id,
                theme=request.form.get("theme", "").strip(),
                verse=verse,
                context=request.form.get("context", "").strip(),
                firman_kristus=request.form.get("firman_kristus", "").strip(),
                questions=questions,
                status=new_status,
                key_message=request.form.get("key_message", "").strip() if division == "ay" else "",
                m1=request.form.get("m1", "").strip() if division == "ay" else "",
                m3=request.form.get("m3", "").strip() if division == "ay" else "",
                m4=request.form.get("m4", "").strip() if division == "ay" else "",
                aplikasi=aplikasi if division == "ay" else [],
                expected_version=expected_version,
            )
            if not saved:
                if action == "autosave":
                    return jsonify({"ok": False, "conflict": True}), 409
                flash("This draft was updated in another tab or by a lead. Reload it before saving your changes.")
                return redirect(url_for("contrib_day", draft_id=draft_id))
            if action == "lead_save":
                db.update_feedback_draft(draft_id, request.form.get("feedback_draft", "").strip())
                flash("Lead edits saved. Feedback remains private until you send it to the writer.")
            elif action == "autosave":
                return jsonify({"ok": True})
            else:
                flash("Submitted for review." if action == "submit" else "Draft saved.")

        elif action == "approve" and is_lead:
            db.review_draft(draft_id, "approved", draft["review_notes"])
            flash(f"Approved {draft['day_name']}.")

        elif action == "request_changes" and is_lead:
            notes = request.form.get("review_notes", "").strip()
            if not notes:
                flash("Add feedback before requesting changes.")
                return redirect(url_for("contrib_day", draft_id=draft_id))
            db.publish_feedback(draft_id, notes, status="changes_requested")
            flash(f"Sent {draft['day_name']} back for changes.")

        elif action == "publish_feedback" and is_lead:
            notes = request.form.get("review_notes", "").strip()
            if not notes:
                flash("Add feedback before sending it to the writer.")
                return redirect(url_for("contrib_day", draft_id=draft_id))
            db.publish_feedback(draft_id, notes)
            flash("Feedback sent to the writer.")

        else:
            abort(403)

        return redirect(url_for("contrib_day", draft_id=draft_id))

    if is_lead:
        day_navigation = db.list_day_drafts(week["id"])
        back_url = url_for("contrib_week", week_id=week["id"])
        back_label = "Week overview"
    else:
        # Writers can navigate only between their own assignments in this
        # devotion week; they never see another writer's unpublished work.
        day_navigation = [
            item for item in db.list_assigned_drafts(me["id"])
            if item["week_id"] == week["id"]
        ]
        back_url = url_for("contrib_dashboard")
        back_label = "My days"

    return render_template(
        "contrib_day.html", draft=draft, is_lead=is_lead, division=division,
        writer_can_edit=is_lead or writer_can_edit, week=week,
        day_navigation=day_navigation, back_url=back_url, back_label=back_label,
    )


@app.route("/contrib/weeks/<int:week_id>/publish", methods=["GET", "POST"])
@require_lead
def contrib_week_publish(week_id):
    week = db.get_week(week_id)
    if not week:
        abort(404)
    if not can_manage_division(week["division"]):
        abort(403)
    days = db.list_day_drafts(week_id)
    division = week["division"]

    if request.method == "POST":
        if any(d["status"] != "approved" for d in days):
            flash("Every day must be approved before publishing.")
            return redirect(url_for("contrib_week", week_id=week_id))

        pdf_cover = uploaded_file("pdf_cover", "image")
        if not pdf_cover:
            return redirect(url_for("contrib_week_publish", week_id=week_id))

        start_date = date.fromisoformat(week["start_date"])
        end_date = start_date + timedelta(days=len(days) - 1)
        title = request.form.get("title", "").strip()
        formatted_questions = [
            [f"{q['text']} ({q['verse']})" if q["verse"] else q["text"] for q in d["questions"]]
            for d in days
        ]

        if division == "ay":
            parsed = {
                "title": title,
                "week": f"Week {start_date.isocalendar()[1]}",
                "month": f"{ID_MONTHS_NAME[start_date.month]} {start_date.year}",
                "period": format_period(start_date, end_date),
                "days": [
                    {
                        "date": d["date_str"], "author": "", "theme": d["theme"], "verse": d["verse"],
                        "key_message": d["key_message"], "context": d["context"],
                        "firman_kristus": d["firman_kristus"], "m1": d["m1"], "m3": d["m3"], "m4": d["m4"],
                        "questions": formatted_questions[i], "aplikasi": d["aplikasi"],
                    }
                    for i, d in enumerate(days)
                ],
            }
            slug = week["published_slug"] or f"ay-{start_date.isoformat()}"
        else:
            parsed = {
                "title": title, "week": "",
                "month": f"{ID_MONTHS_NAME[start_date.month]} {start_date.year}",
                "period": format_period(start_date, end_date),
                "days": [
                    {
                        "date": d["date_str"], "theme": d["theme"], "verse": d["verse"],
                        "context": d["context"], "firman_kristus": d["firman_kristus"],
                        "questions": formatted_questions[i],
                    }
                    for i, d in enumerate(days)
                ],
                "start_date": week["start_date"],
            }
            slug = week["published_slug"] or make_slug_umum(start_date)

        pdf_path = pdf_key(slug)
        image_path = f"uploads/{slug}_cover_" + secure_filename(pdf_cover.filename)
        try:
            save_upload(pdf_cover, image_path)
            with local_asset(image_path, None) as cover_local:
                if division == "ay":
                    with current_bg() as bg:
                        pdf_buffer, _ = build_pdf("ay", parsed, cover_local, bg)
                else:
                    pdf_buffer, _ = build_pdf("umum", parsed, cover_local)
            save_pdf_atomically(pdf_buffer, pdf_path)
        except (OSError, ValueError):
            _delete_file(image_path)
            app.logger.exception("Could not publish collaborative devotion")
            flash("Could not generate the PDF. The week was not published.")
            return redirect(url_for("contrib_week_publish", week_id=week_id))

        publish_local = request.form.get("publish_at", "").strip()
        publish_at = parse_publish_at(publish_local)
        if not publish_at:
            flash("Choose a valid publication date and time.")
            return redirect(url_for("contrib_week_publish", week_id=week_id))

        db.upsert_devotion(
            slug=slug, title=parsed["title"], week=parsed["week"], month=parsed["month"],
            period=parsed["period"], publish_at_utc=publish_at, parsed=parsed,
            pdf_path=pdf_path, image_path=image_path, hero_path=None, division=division,
        )
        db.mark_week_published(week_id, slug)
        flash(f"Published “{parsed['title'] or slug}”.")
        return redirect(url_for("contrib_dashboard"))

    return render_template("contrib_publish.html", week=week, days=days)


# ---------------------------------------------------------- PDF design editor
def design_actor():
    """Who is editing designs: ('admin', None), ('contrib', contributor) or None."""
    if session.get("admin"):
        return "admin", None
    contributor = current_contributor()
    return ("contrib", contributor) if contributor else None


def require_designer(view):
    """Admin or any signed-in contributor may open/draft designs; only the
    admin may publish (see design_publish)."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not design_actor():
            if request.path.startswith("/admin/design/api/"):
                abort(401)
            return redirect(url_for("login", mode="super", next=request.path))
        return view(*args, **kwargs)
    return wrapper


def _division_arg(value=None):
    division = value or request.args.get("division") or "ay"
    if division not in ("ay", "umum"):
        abort(400)
    return division


def _default_template(division):
    return templates_default.ay() if division == "ay" else templates_default.umum()


def _template_or_404(template_id):
    row = db.get_template(template_id)
    if not row:
        abort(404)
    return row


def _author_label(actor):
    kind, contributor = actor
    return "admin" if kind == "admin" else f"contrib:{contributor['id']}"


def _can_edit_template(row, actor):
    kind, _ = actor
    if kind == "admin":
        return True
    return row["status"] == "draft" and row["author"] == _author_label(actor)


def _json_template(body):
    try:
        return render.validate_template(body)
    except render.TemplateError as exc:
        abort(make_response(jsonify(error=str(exc)), 400))


@app.route("/admin/design/api/templates")
@require_designer
def design_list():
    division = _division_arg()
    live = db.get_live_template(division)
    actor = design_actor()
    rows = db.list_templates(division)
    if actor[0] != "admin":  # contributors see the live design and their own drafts
        mine = _author_label(actor)
        rows = [r for r in rows if r["status"] == "live" or r["author"] == mine]
    return jsonify(templates=rows, live_id=live[0] if live else None)


@app.route("/admin/design/api/default/<division>")
@require_designer
def design_default(division):
    return jsonify(template=_default_template(_division_arg(division)))


@app.route("/admin/design/api/template/<int:template_id>")
@require_designer
def design_get(template_id):
    row = _template_or_404(template_id)
    actor = design_actor()
    if actor[0] != "admin" and row["status"] != "live" and row["author"] != _author_label(actor):
        abort(403)
    return jsonify(id=row["id"], name=row["name"], status=row["status"], division=row["division"],
                   author=row["author"], template=row["template"])


@app.route("/admin/design/api/template", methods=["POST"])
@require_designer
def design_save():
    """Create a draft, or update a draft you may edit. Live designs are never
    edited in place: saving from one creates a new draft."""
    body = request.get_json(silent=True) or {}
    division = _division_arg(body.get("division"))
    name = str(body.get("name") or "Untitled design").strip()[:80]
    template = _json_template(body.get("template"))
    actor = design_actor()
    template_id = body.get("id")
    if template_id:
        row = _template_or_404(int(template_id))
        if row["status"] == "draft" and _can_edit_template(row, actor):
            db.update_template(row["id"], name, template)
            return jsonify(id=row["id"], status="draft")
    new_id = db.save_template(division, name, template, status="draft", author=_author_label(actor))
    return jsonify(id=new_id, status="draft")


@app.route("/admin/design/api/copy", methods=["POST"])
@require_designer
def design_copy():
    """Copy a design (saved or the one on screen) into AY or Umum as a new draft.
    Elements are kept; the target division's own cover/background art is not
    touched, so check the preview after copying."""
    body = request.get_json(silent=True) or {}
    to = _division_arg(body.get("to"))
    template = _json_template(body.get("template"))
    template["division"] = to
    name = str(body.get("name") or "Copied design").strip()[:70]
    src = str(body.get("from") or "")
    if src and src != to:
        name = f"{name} (from {src})"[:80]
    else:
        name = f"{name} (copy)"[:80]
    new_id = db.save_template(to, name, template, status="draft", author=_author_label(design_actor()))
    return jsonify(id=new_id, division=to, name=name, status="draft")


@app.route("/admin/design/api/publish/<int:template_id>", methods=["POST"])
@require_admin
def design_publish(template_id):
    _template_or_404(template_id)
    db.publish_template(template_id)
    return jsonify(ok=True)


@app.route("/admin/design/api/template/<int:template_id>", methods=["DELETE"])
@require_designer
def design_delete(template_id):
    row = _template_or_404(template_id)
    if row["status"] == "live" or not _can_edit_template(row, design_actor()):
        abort(403)
    db.delete_template(template_id)
    return jsonify(ok=True)


@app.route("/admin/design/api/assets")
@require_designer
def design_assets():
    """Image references a design may use (bundled icons + static art)."""
    found = []
    for folder in ("icons", "static"):
        base = os.path.join(BASE_DIR, folder)
        for name in sorted(os.listdir(base)):
            if name.lower().endswith((".png", ".jpg", ".jpeg")):
                found.append(f"{folder}/{name}")
    found += _design_index()
    return jsonify(images=found, fonts=sorted(render.FONT_FILES), tokens=["bg", "cover"])


def _preview_data(division):
    """Newest real devotion for the division (first day only), else a tiny sample."""
    devs = db.list_all(division)
    if devs:
        data = dict(devs[0]["data"])
        data["days"] = data["days"][:1]
        return data, devs[0].get("image_path")
    day = {"date": "Minggu, 7 Juni 2026", "author": "", "theme": "Tema contoh", "verse": "Yunus 1:1-2",
           "key_message": "Pesan kunci contoh", "context": "Konteks contoh.", "firman_kristus": "Firman Kristus contoh.",
           "m1": "M1 contoh", "m3": "M3 contoh", "m4": "Satu\nDua", "questions": ["Pertanyaan satu?"], "aplikasi": ["Aplikasi satu."]}
    return {"week": "Week 1", "month": "Juni 2026", "period": "1-7 Juni", "title": "Contoh", "days": [day]}, None


@app.route("/admin/design")
@require_designer
def design_page():
    division = _division_arg()
    actor = design_actor()
    return render_template("admin_design.html", division=division, is_admin=actor[0] == "admin",
                           fonts=render.FONT_FILES)


@app.route("/admin/design/api/sample/<division>")
@require_designer
def design_sample(division):
    data, _ = _preview_data(_division_arg(division))
    day = data["days"][0]
    return jsonify(day=day, title=data.get("title", ""), week=data.get("week", ""), month=data.get("month", ""), period=data.get("period", ""), page=1)


@app.route("/admin/design/cover/<division>")
@require_designer
def design_cover(division):
    """The newest devotion's cover image (or the default) for the editor canvas."""
    _, image_key = _preview_data(_division_arg(division))
    default_cover = os.path.join(BASE_DIR, FIXED_BG)
    with local_asset(key_for(image_key), default_cover) as cover:
        with open(cover, "rb") as fh:
            blob = fh.read()
    resp = make_response(blob)
    resp.headers["Content-Type"] = "image/png" if blob[:4] == b"\x89PNG" else "image/jpeg"
    resp.headers["Cache-Control"] = "private, max-age=60"
    return resp


DESIGN_IMAGE_MAX = 4 * 1024 * 1024
DESIGN_INDEX_KEY = "designs/_index.json"


def _design_index():
    """Refs of images uploaded through the editor (small JSON list in storage)."""
    try:
        if store.exists(DESIGN_INDEX_KEY):
            return [r for r in json.loads(store.get_bytes(DESIGN_INDEX_KEY)) if render.DESIGN_UPLOAD_RE.match(r)]
    except Exception:
        app.logger.exception("Could not read design image index")
    return []


@app.route("/admin/design/api/upload", methods=["POST"])
@require_designer
def design_upload():
    """Image for use inside a design. Stored as designs/<hash>.<ext>."""
    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(error="Choose an image."), 400
    ext = os.path.splitext(secure_filename(f.filename).lower())[1]
    if ext not in (".png", ".jpg", ".jpeg"):
        return jsonify(error="Only PNG or JPG images."), 400
    blob = f.read()
    if len(blob) > DESIGN_IMAGE_MAX:
        return jsonify(error="Image is over 4 MB."), 400
    if not (blob[:4] == b"\x89PNG" or blob[:3] == b"\xff\xd8\xff"):
        return jsonify(error="That file isn't a valid PNG/JPG."), 400
    is_png = blob[:4] == b"\x89PNG"
    ref = "designs/" + hashlib.sha1(blob).hexdigest()[:16] + (".png" if is_png else ".jpg")
    store.put_bytes(ref, blob, "image/png" if is_png else "image/jpeg")
    index = _design_index()
    if ref not in index:
        index.append(ref)
        store.put_bytes(DESIGN_INDEX_KEY, json.dumps(index[-200:]).encode(), "application/json")
    return jsonify(ref=ref)


@app.route("/admin/design/upload/<name>")
@require_designer
def design_upload_get(name):
    ref = f"designs/{name}"
    if not render.DESIGN_UPLOAD_RE.match(ref):
        abort(404)
    resp = serve_stored(ref)
    resp.headers["Cache-Control"] = "private, max-age=3600"
    return resp


@app.route("/admin/design/api/preview", methods=["POST"])
@require_designer
def design_preview():
    body = request.get_json(silent=True) or {}
    division = _division_arg(body.get("division"))
    template = _json_template(body.get("template"))
    data, image_key = _preview_data(division)
    default_cover = os.path.join(BASE_DIR, FIXED_BG)
    with local_asset(key_for(image_key), default_cover) as cover, current_bg() as bg:
        with pdfgen.design_assets(template) as extra:
            buffer = render.render_pdf(template, data, cover, bg if division == "ay" else None, extra_assets=extra)
    return send_file(buffer, mimetype="application/pdf", download_name="preview.pdf")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
