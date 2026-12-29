"""Single entry point the app uses to make a devotion PDF.

Uses the division's live template (database) or the built-in default, rendered
by render.py. If rendering fails for any reason the original hard-coded
generators are used instead, so publishing never breaks because of a design.
"""
import logging
import os

import db
import render
import templates_default
from pdf import generate_pdf_from_data
from pdf_umum import generate_pdf_from_data_umum

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
log = logging.getLogger(__name__)


def template_for(division, template=None):
    """(id or None, template dict). `template` overrides (used by previews)."""
    if template is not None:
        return None, template
    try:
        live = db.get_live_template(division)
    except Exception:  # DB trouble must not block PDF generation
        log.exception("Could not load live template")
        live = None
    if live:
        return live
    return None, (templates_default.ay() if division == "ay" else templates_default.umum())


def build_pdf(division, data, cover_path, bg_path=None, template=None):
    """Return (BytesIO, filename) for a parsed devotion."""
    tpl_id, tpl = template_for(division, template)
    try:
        bg = os.path.join(BASE_DIR, bg_path) if bg_path else None
        buf = render.render_pdf(tpl, data, cover_path, bg)
        return buf, f"Devotion {division}_{data.get('period', '')}.pdf"
    except Exception:
        log.exception("Template render failed (template %s); using the built-in design", tpl_id)
        if division == "ay":
            return generate_pdf_from_data(data, cover_path, bg_path)
        return generate_pdf_from_data_umum(data, cover_path)
