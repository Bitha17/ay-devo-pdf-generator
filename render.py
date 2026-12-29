"""Template-driven PDF renderer.

A design is a JSON template (see EDITOR-PLAN.md): a cover page plus one "day"
page layout made of absolutely positioned elements. Coordinates are PDF points
with the origin at the TOP-LEFT of the page (reportlab's is bottom-left; the
conversion happens here only).

Element types
  text    one box of text (bound to a field or static), fit = "area" (shrink to
          the box) or "size" (exact font size, clipped to the box)
  stack   several blocks flowing top to bottom inside one box (headings with
          icons, paragraphs, numbered lists, rules, rows), always shrunk to fit
  bullets one white-square bullet per line of a field
  image   a static image (icon / logo / upload key)
  rect    filled / stroked rectangle
"""
import os
import re
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (HRFlowable, Image, KeepInFrame, Paragraph,
                                Spacer, Table, TableStyle)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PAGE_W, PAGE_H = A4

# name used in templates -> TTF file (relative to fonts/)
FONT_FILES = {
    "TitleFont": "PoynterOldStyle/PoynterOldstyleText-Roman.ttf",
    "BodyFont": "Outfit/Outfit-Regular.ttf",
    "BodyFont-Bold": "Outfit/Outfit-Bold.ttf",
    "BodyFont-Italic": "Inter/Inter_18pt-Italic.ttf",
    "BodyFont-BoldItalic": "Inter/Inter_18pt-BoldItalic.ttf",
    "Body2Font": "Outfit/Outfit-SemiBold.ttf",
    "HeadingFont": "BiondiSans/biondi-sans-bd.ttf",
    "PageFont": "BiondiSans/biondi-sans-rg.ttf",
}
_registered = False


def register_fonts():
    global _registered
    if _registered:
        return
    for name, rel in FONT_FILES.items():
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, os.path.join(BASE_DIR, "fonts", rel)))
    pdfmetrics.registerFontFamily("BodyFont", normal="BodyFont", bold="BodyFont-Bold",
                                  italic="BodyFont-Italic", boldItalic="BodyFont-BoldItalic")
    _registered = True


_ALIGN = {"left": TA_LEFT, "center": TA_CENTER, "right": TA_RIGHT, "justify": TA_JUSTIFY}


def _color(v, default="#000000"):
    return colors.HexColor(v or default)


def _style(spec, name="S", k=1.0):
    """ParagraphStyle from a plain dict (font, size, leading, color, align, ...).
    `k` scales every size-like value (used by the stepped auto-fit)."""
    size = float(spec.get("size", 10))
    return ParagraphStyle(
        name=name,
        fontName=spec.get("font", "BodyFont"),
        fontSize=size * k,
        leading=float(spec.get("leading") or size * 1.2) * k,
        textColor=_color(spec.get("color")),
        alignment=_ALIGN.get(spec.get("align", "left"), TA_LEFT),
        leftIndent=float(spec.get("leftIndent", 0)) * k,
        firstLineIndent=float(spec.get("firstLineIndent", 0)) * k,
        spaceBefore=float(spec.get("spaceBefore", 0)) * k,
        spaceAfter=float(spec.get("spaceAfter", 0)) * k,
    )


_FIELD = re.compile(r"\{([a-z_.0-9]+)\}")


def lookup(ctx, path):
    cur = ctx
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part, "")
        else:
            return ""
    return cur


def fill(text, ctx):
    return _FIELD.sub(lambda m: str(lookup(ctx, m.group(1)) or ""), text)


def _text_of(el, ctx):
    if el.get("bind"):
        v = lookup(ctx, el["bind"])
        t = "\n".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v or "")
    else:
        t = fill(el.get("text", ""), ctx)
    if el.get("transform") == "upper":
        t = t.upper()
    if el.get("paragraph_breaks"):
        t = t.replace("\n", "<br/><br/>")
    return t


IMAGE_DIRS = ("icons/", "static/")


def _resolve_image(ref, assets):
    if ref in assets:
        return assets[ref]
    if not any(ref.startswith(d) for d in IMAGE_DIRS) or ".." in ref:
        return None
    p = os.path.join(BASE_DIR, ref)
    return p if os.path.isfile(p) else None


# ----------------------------- element drawing -----------------------------

def _draw_flowable(c, flow, x, y, w, h):
    """Place a flowable in the (x, y-from-top, w, h) box."""
    flow.wrapOn(c, w, h)
    flow.drawOn(c, x, PAGE_H - y - h)


def _holder(content, el, w, h):
    """Table cell the way pdf.py did it: fixed box, padding, alignment."""
    pad = el.get("pad", [0, 0, 0, 0])  # left, top, right, bottom
    aw, ah = w - pad[0] - pad[2], h - pad[1] - pad[3]
    mode = "shrink" if el.get("fit", "area") == "area" else "truncate"
    frame = KeepInFrame(maxWidth=aw, maxHeight=ah, content=content, mode=mode)
    t = Table([[frame]], colWidths=[w], rowHeights=[h])
    t.setStyle(TableStyle([
        ("ALIGN", (0, 0), (-1, -1), el.get("halign", "left").upper()),
        ("VALIGN", (0, 0), (-1, -1), el.get("valign", "top").upper()),
        ("LEFTPADDING", (0, 0), (-1, -1), pad[0]),
        ("TOPPADDING", (0, 0), (-1, -1), pad[1]),
        ("RIGHTPADDING", (0, 0), (-1, -1), pad[2]),
        ("BOTTOMPADDING", (0, 0), (-1, -1), pad[3]),
    ]))
    return t


def _el_text(c, el, ctx, assets):
    txt = _text_of(el, ctx)
    if not txt.strip():
        return
    para = Paragraph(txt, _style(el, el.get("id", "t")))
    if not el.get("halign"):
        el = dict(el, halign="left" if el.get("align") in (None, "justify") else el["align"])
    _draw_flowable(c, _holder([para], el, el["w"], el["h"]), el["x"], el["y"], el["w"], el["h"])


def _white_bullet(text, style, text_w):
    box = Table([[""]], colWidths=6, rowHeights=6)
    box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.white),
                             ("GRID", (0, 0), (-1, -1), 0.5, colors.white)]))
    return Table([[box, Paragraph(text, style)]], colWidths=[10, text_w], style=TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (0, 0), 4),
        ("TOPPADDING", (1, 0), (1, 0), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))


def _el_bullets(c, el, ctx, assets):
    style = _style(el, "b")
    lines = [ln.strip() for ln in _text_of(el, ctx).split("\n") if ln.strip()]
    if not lines:
        return
    flow = [_white_bullet(ln, style, el["w"] - 20) for ln in lines]
    _draw_flowable(c, _holder(flow, el, el["w"], el["h"]), el["x"], el["y"], el["w"], el["h"])


def _el_image(c, el, ctx, assets):
    p = _resolve_image(el.get("ref", ""), assets)
    if p:
        c.drawImage(p, el["x"], PAGE_H - el["y"] - el["h"], width=el["w"], height=el["h"],
                    mask="auto", preserveAspectRatio=bool(el.get("keep_ratio")))


def _el_rect(c, el, ctx, assets):
    c.saveState()
    if el.get("fill"):
        c.setFillColor(_color(el["fill"]))
    if el.get("stroke"):
        c.setStrokeColor(_color(el["stroke"]))
        c.setLineWidth(float(el.get("stroke_w", 1)))
    c.rect(el["x"], PAGE_H - el["y"] - el["h"], el["w"], el["h"],
           fill=1 if el.get("fill") else 0, stroke=1 if el.get("stroke") else 0)
    c.restoreState()


def _stack_blocks(el, ctx, assets, k=1.0):
    flow = []
    w = el["w"]
    for b in el.get("blocks", []):
        kind = b.get("kind")
        if b.get("show_if") and not lookup(ctx, b["show_if"]):
            continue
        st = _style(b.get("style", {}), "blk", k)
        if kind == "heading":
            icon = _resolve_image(b.get("icon", ""), assets)
            cells = [Paragraph(fill(b.get("text", ""), ctx), st)]
            cols = [w]
            if icon:
                cells.append(Image(icon, width=b.get("icon_w", 12), height=b.get("icon_h", 14)))
                cols = [w * b.get("split", 0.6), w * (1 - b.get("split", 0.6))]
            t = Table([cells], colWidths=cols, rowHeights=[b.get("h", 20)])
            pl, pt, pr, pb = b.get("pad", [3, 2, 0, 0])
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), b.get("valign", "TOP").upper()),
                                   ("LEFTPADDING", (0, 0), (-1, -1), pl),
                                   ("TOPPADDING", (0, 0), (-1, -1), pt),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), pr),
                                   ("BOTTOMPADDING", (0, 0), (-1, -1), pb)]))
            flow.append(t)
        elif kind == "label":  # plain section label (no icon)
            flow.append(Paragraph(fill(b.get("text", ""), ctx), st))
        elif kind == "paragraphs":
            txt = lookup(ctx, b.get("bind", "")) if b.get("bind") else fill(b.get("text", ""), ctx)
            if b.get("separate"):  # one paragraph per line (Umum)
                for part in str(txt or "").split("\n"):
                    if part.strip():
                        flow.append(Paragraph(part, st))
            elif txt:
                flow.append(Paragraph(str(txt).replace("\n", "<br/><br/>"), st))
        elif kind == "numbered":
            for i, item in enumerate(lookup(ctx, b.get("bind", "")) or [], start=1):
                flow.append(Paragraph(f"{i}. {item}", st))
        elif kind == "spacer":
            flow.append(Spacer(1, b.get("h", 6)))
        elif kind == "rule":
            flow.append(HRFlowable(width="100%", thickness=b.get("thickness", 1),
                                   color=_color(b.get("color", "#1A1A1A"))))
        elif kind == "row":  # logo + text, or date | verse
            cells, cols = [], []
            for cell in b.get("cells", []):
                if cell.get("image"):
                    p = _resolve_image(cell["image"], assets)
                    cells.append(Image(p, width=cell["w"], height=cell["h"]) if p else "")
                else:
                    txt = fill(cell.get("text", ""), ctx)
                    txt = txt.upper() if cell.get("transform") == "upper" else txt
                    cells.append(Paragraph(txt, _style(cell.get("style", {}), "cell", k)))
                cols.append(cell["colw"] if "colw" in cell else w * cell.get("frac", 1))
            if sum(cols) <= 0:
                continue
            cols = [cl if cl > 0 else w - sum(x for x in cols if x > 0) for cl in cols]
            t = Table([cells], colWidths=cols)
            t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                   ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                   ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
            flow.append(t)
    return flow


DEFAULT_STEPS = [1.0, 0.93, 0.86, 0.79, 0.72, 0.65, 0.58, 0.5]


def _fits(flow, w, h):
    from reportlab.platypus import Frame
    f = Frame(0, 0, w, h, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    rest = list(flow)
    f.addFromList(rest, Canvas(BytesIO()))
    return not rest


def _el_stack_steps(c, el, ctx, assets):
    """Largest font scale from `steps` at which everything fits the box."""
    from reportlab.platypus import Frame
    flow = []
    for k in el.get("steps", DEFAULT_STEPS):
        flow = _stack_blocks(el, ctx, assets, k)
        if _fits(flow, el["w"], el["h"]):
            break
    flow = _stack_blocks(el, ctx, assets, k)  # fresh flowables for the real draw
    Frame(el["x"], PAGE_H - el["y"] - el["h"], el["w"], el["h"], leftPadding=0, rightPadding=0,
          topPadding=0, bottomPadding=0).addFromList(flow, c)


def _el_stack(c, el, ctx, assets):
    if el.get("fit") == "steps":
        return _el_stack_steps(c, el, ctx, assets)
    flow = _stack_blocks(el, ctx, assets)
    if not flow:
        return
    pl, pt, pr, pb = el.get("pad", [0, 0, 0, 0])
    frame = KeepInFrame(maxWidth=el["w"], maxHeight=el["h"], content=flow,
                        mode="shrink" if el.get("fit", "area") == "area" else "truncate")
    t = Table([[frame]], colWidths=[el["w"]], rowHeights=[el["h"]])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), pl), ("RIGHTPADDING", (0, 0), (-1, -1), pr),
                           ("TOPPADDING", (0, 0), (-1, -1), pt), ("BOTTOMPADDING", (0, 0), (-1, -1), pb)]))
    _draw_flowable(c, t, el["x"], el["y"], el["w"], el["h"])


_DRAW = {"text": _el_text, "bullets": _el_bullets, "image": _el_image,
         "rect": _el_rect, "stack": _el_stack}


def draw_page(c, elements, ctx, assets):
    for el in elements:
        if el.get("hidden"):
            continue
        fn = _DRAW.get(el.get("type"))
        if fn:
            fn(c, el, ctx, assets)


# --------------------------------- document ---------------------------------

def render_pdf(template, data, cover_path, bg_path=None, title=None, extra_assets=None):
    """Render `data` (parsed devotion: week/month/period/days...) with `template`.

    cover_path: image drawn full-page on page 1. bg_path: day-page background
    (the template can also reference it as image ref "bg")."""
    register_fonts()
    buf = BytesIO()
    c = Canvas(buf, pagesize=A4)
    c.setTitle(title or "Devotion")
    assets = {"bg": bg_path, "cover": cover_path}
    assets.update(extra_assets or {})
    pages = [template["day"]] + list(template.get("extra_pages") or [])
    base = {k: data.get(k, "") for k in ("week", "month", "period", "title")}

    def paint(page_tpl, ctx):
        bgspec = page_tpl.get("background", {"type": "none"})
        if bgspec.get("type") == "image":
            p = assets.get(bgspec.get("ref"), None) or _resolve_image(bgspec.get("ref", ""), assets)
            if p:
                c.drawImage(p, 0, 0, width=PAGE_W, height=PAGE_H)
        elif bgspec.get("type") == "color":
            c.saveState()
            c.setFillColor(_color(bgspec.get("value"), "#FFFFFF"))
            c.rect(0, 0, PAGE_W, PAGE_H, fill=1, stroke=0)
            c.restoreState()
        draw_page(c, page_tpl.get("elements", []), ctx, assets)
        c.showPage()

    # page 1: cover — a designed page if the template has one, else the plain image
    if template.get("cover"):
        first = data["days"][0] if data.get("days") else {}
        paint(template["cover"], dict(base, day=first, page=0))
    else:
        if cover_path:
            c.drawImage(cover_path, 0, 0, width=PAGE_W, height=PAGE_H)
        c.showPage()

    for n, day in enumerate(data["days"], start=1):
        ctx = dict(base, day=day, page=n)
        for page_tpl in pages:  # every day can span several pages
            paint(page_tpl, ctx)
    c.save()
    buf.seek(0)
    return buf


# ------------------------------- validation --------------------------------
ELEMENT_TYPES = ("text", "stack", "bullets", "image", "rect")
BLOCK_KINDS = ("heading", "label", "paragraphs", "numbered", "spacer", "rule", "row")
MAX_ELEMENTS, MAX_BLOCKS, MAX_EXTRA_PAGES = 60, 60, 5
_STR_LIMIT = 2000
_NUM_KEYS = ("x", "y", "w", "h", "size", "leading", "leftIndent", "firstLineIndent",
             "spaceBefore", "spaceAfter", "icon_w", "icon_h", "split", "thickness",
             "stroke_w", "colw", "frac")


class TemplateError(ValueError):
    pass


def _clean_style(st):
    if not isinstance(st, dict):
        return {}
    out = {}
    for k, v in st.items():
        if k in _NUM_KEYS:
            out[k] = _num(v, k)
        elif k == "font":
            if v not in FONT_FILES:
                raise TemplateError(f"unknown font {v!r}")
            out[k] = v
        elif k == "color":
            out[k] = _hex(v)
        elif k == "align":
            if v not in _ALIGN:
                raise TemplateError("bad align")
            out[k] = v
    return out


def _num(v, key="number"):
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise TemplateError(f"{key} must be a number")
    if f != f or abs(f) > 5000:
        raise TemplateError(f"{key} out of range")
    return f


def _hex(v):
    if not (isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v)):
        raise TemplateError("colors must look like #RRGGBB")
    return v


def _str(v):
    if not isinstance(v, str) or len(v) > _STR_LIMIT:
        raise TemplateError("text too long or not text")
    return v


DESIGN_UPLOAD_RE = re.compile(r"^designs/[A-Za-z0-9_.-]{1,80}$")


def uploaded_refs(tpl):
    """All `designs/...` image refs a (validated) template uses."""
    refs = set()
    pages = [tpl.get("day")] + list(tpl.get("extra_pages") or []) + [tpl.get("cover")]
    for pg in pages:
        if not pg:
            continue
        bg = pg.get("background") or {}
        if bg.get("type") == "image":
            refs.add(bg.get("ref", ""))
        for el in pg.get("elements", []):
            refs.add(el.get("ref", ""))
            for b in el.get("blocks", []) or []:
                refs.add(b.get("icon", ""))
                for cell in b.get("cells", []) or []:
                    refs.add(cell.get("image", ""))
    return {r for r in refs if DESIGN_UPLOAD_RE.match(r or "")}


def validate_template(tpl):
    """Return a cleaned copy of an untrusted template or raise TemplateError."""
    if not isinstance(tpl, dict) or not isinstance(tpl.get("day"), dict):
        raise TemplateError("template needs a 'day' page")
    extra = tpl.get("extra_pages") or []
    if not isinstance(extra, list) or len(extra) > MAX_EXTRA_PAGES:
        raise TemplateError("too many extra pages")
    out = {"version": 1, "name": _str(str(tpl.get("name", ""))[:80]),
           "division": tpl.get("division", ""), "day": _clean_page(tpl["day"])}
    if extra:
        out["extra_pages"] = [_clean_page(p) for p in extra]
    if tpl.get("cover"):
        out["cover"] = _clean_page(tpl["cover"])
    return out


def _clean_page(day):
    if not isinstance(day, dict):
        raise TemplateError("bad page")
    bg = day.get("background") or {"type": "none"}
    if bg.get("type") == "image":
        bgc = {"type": "image", "ref": _str(bg.get("ref", "bg"))}
    elif bg.get("type") == "color":
        bgc = {"type": "color", "value": _hex(bg.get("value", "#FFFFFF"))}
    else:
        bgc = {"type": "none"}
    els = day.get("elements", [])
    if not isinstance(els, list) or len(els) > MAX_ELEMENTS:
        raise TemplateError("too many elements")
    clean_els = []
    for el in els:
        if not isinstance(el, dict) or el.get("type") not in ELEMENT_TYPES:
            raise TemplateError("bad element")
        c = {"type": el["type"], "id": _str(str(el.get("id", ""))[:40])}
        for k in ("x", "y", "w", "h"):
            c[k] = _num(el.get(k, 0), k)
        if c["w"] <= 0 or c["h"] <= 0:
            raise TemplateError("elements need a positive width and height")
        c.update(_clean_style(el))
        for k in ("bind", "text", "ref", "transform", "fit", "halign", "valign"):
            if k in el:
                c[k] = _str(el[k])
        for k in ("hidden", "paragraph_breaks", "keep_ratio"):
            if k in el:
                c[k] = bool(el[k])
        if "fill" in el and el["fill"]:
            c["fill"] = _hex(el["fill"])
        if "stroke" in el and el["stroke"]:
            c["stroke"] = _hex(el["stroke"])
        if "pad" in el:
            pad = el["pad"]
            if not (isinstance(pad, list) and len(pad) == 4):
                raise TemplateError("pad needs 4 numbers")
            c["pad"] = [_num(p, "pad") for p in pad]
        if "steps" in el:
            c["steps"] = [_num(p, "steps") for p in el["steps"][:12]]
        if c["type"] == "stack":
            blocks = el.get("blocks", [])
            if not isinstance(blocks, list) or len(blocks) > MAX_BLOCKS:
                raise TemplateError("too many blocks")
            c["blocks"] = [_clean_block(b) for b in blocks]
        clean_els.append(c)
    return {"background": bgc, "elements": clean_els}


def _clean_block(b):
    if not isinstance(b, dict) or b.get("kind") not in BLOCK_KINDS:
        raise TemplateError("bad block")
    c = {"kind": b["kind"]}
    for k in ("text", "bind", "icon", "show_if", "valign", "transform"):
        if k in b:
            c[k] = _str(b[k])
    for k in _NUM_KEYS:
        if k in b:
            c[k] = _num(b[k], k)
    if "color" in b:
        c["color"] = _hex(b["color"])
    if "separate" in b:
        c["separate"] = bool(b["separate"])
    if "pad" in b:
        c["pad"] = [_num(p, "pad") for p in b["pad"][:4]]
    if "style" in b:
        c["style"] = _clean_style(b["style"])
    if "cells" in b:
        c["cells"] = []
        for cell in b["cells"][:6]:
            cc = {}
            for k in ("text", "image", "transform"):
                if k in cell:
                    cc[k] = _str(cell[k])
            for k in ("w", "h", "colw", "frac"):
                if k in cell:
                    cc[k] = _num(cell[k], k)
            if "style" in cell:
                cc["style"] = _clean_style(cell["style"])
            c["cells"].append(cc)
    return c
