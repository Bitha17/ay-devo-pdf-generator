"""Render the /guide page to a PDF (A4) with reportlab. Usage: python scripts/guide_pdf.py out.pdf"""
import os, re, sys
from html import unescape
from html.parser import HTMLParser

os.environ.setdefault("ADMIN_PASSWORD", "x-guide-pdf-123456")
os.environ.setdefault("SECRET_KEY", "k" * 40)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import app as A

FONTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts")
for name, rel in (("G", "Outfit/Outfit-Regular.ttf"), ("G-B", "Outfit/Outfit-Bold.ttf"),
                  ("G-I", "Inter/Inter_18pt-Italic.ttf"), ("G-BI", "Inter/Inter_18pt-BoldItalic.ttf"),
                  ("GM", "Inter/Inter_18pt-Italic.ttf")):
    pdfmetrics.registerFont(TTFont(name, os.path.join(FONTS, rel)))
pdfmetrics.registerFontFamily("G", normal="G", bold="G-B", italic="G-I", boldItalic="G-BI")

NAVY = colors.HexColor("#1F2A44")
base = ParagraphStyle("b", fontName="G", fontSize=10, leading=14.5, textColor=colors.HexColor("#1a1a1a"))
styles = {
    "h1": ParagraphStyle("h1", parent=base, fontSize=24, leading=28, textColor=NAVY, spaceAfter=6),
    "h2": ParagraphStyle("h2", parent=base, fontName="G-B", fontSize=15, leading=19, textColor=NAVY, spaceBefore=14, spaceAfter=6),
    "h3": ParagraphStyle("h3", parent=base, fontName="G-B", fontSize=11.5, leading=15, spaceBefore=8, spaceAfter=3),
    "p": ParagraphStyle("p", parent=base, spaceAfter=5),
    "cell": ParagraphStyle("cell", parent=base, fontSize=9, leading=12.5),
    "tip": ParagraphStyle("tip", parent=base, backColor=colors.HexColor("#FBF1DC"), borderPadding=6, spaceBefore=6, spaceAfter=8),
}


def inline(html):
    html = re.sub(r"<code>(.*?)</code>", r'<font name="Courier" color="#7A3E00">\1</font>', html, flags=re.S)
    html = re.sub(r"<(/?)strong>", r"<\1b>", html)
    html = re.sub(r"<(/?)em>", r"<\1i>", html)
    html = re.sub(r"<a [^>]*>(.*?)</a>", r"\1", html, flags=re.S)
    html = re.sub(r"<(?!/?(b|i|font)\b)[^>]+>", "", html)
    html = re.sub("[\U0001F000-\U0001FFFF]\ufe0f?", "", html)   # emoji have no glyph in these fonts
    return re.sub(r"\s+", " ", html).strip()


def blocks(markup):
    """Split the guide into top-level blocks with a small regex walker (the page is simple, flat HTML)."""
    out = []
    pos = 0
    pat = re.compile(r'<(h1|h2|h3|p|ul|ol|table|div|figure)\b([^>]*)>(.*?)</\1>', re.S)
    for m in pat.finditer(markup):
        tag, attrs, inner = m.groups()
        if 'class="toc"' in attrs or 'class="eyebrow"' in attrs:
            continue
        out.append((tag, attrs, inner))
    return out


def table(inner):
    rows = []
    for r in re.findall(r"<tr>(.*?)</tr>", inner, re.S):
        cells = re.findall(r"<(t[hd])[^>]*>(.*?)</t[hd]>", r, re.S)
        rows.append([Paragraph(("<b>%s</b>" % inline(c)) if t == "th" else inline(c), styles["cell"]) for t, c in cells])
    ncol = max(len(r) for r in rows)
    width = A4[0] - 32 * mm
    widths = [width * 0.3, width * 0.7] if ncol == 2 else [width * 0.22, width * 0.18, width * 0.60] if ncol == 3 else None
    t = Table(rows, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#B8B8B8")),
                           ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF0F5")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5)]))
    return t


def build(path):
    html = A.app.test_client().get("/guide").data.decode()
    guide = html[html.index('<div class="guide">') + len('<div class="guide">'):]
    flow = []
    for tag, attrs, inner in blocks(guide):
        if tag in ("h1", "h2", "h3"):
            flow.append(Paragraph(inline(inner), styles[tag]))
        elif tag == "p":
            flow.append(Paragraph(inline(inner), styles["p"]))
        elif tag in ("ul", "ol"):
            items = [ListItem(Paragraph(inline(li), styles["p"]), leftIndent=14) for li in re.findall(r"<li>(.*?)</li>", inner, re.S)]
            flow.append(ListFlowable(items, bulletType="1" if tag == "ol" else "bullet", start=None if tag == "ul" else 1,
                                     leftIndent=14, bulletFontName="G", bulletFontSize=9))
        elif tag == "table":
            flow += [table(inner), Spacer(1, 6)]
        elif tag == "figure":
            src = re.search(r'src="[^"]*?/static/(guide/[^"?]+)', inner)
            cap = re.search(r"<figcaption>(.*?)</figcaption>", inner, re.S)
            if src:
                from reportlab.lib.utils import ImageReader
                img_path = os.path.join(os.path.dirname(FONTS), "static", src.group(1))
                iw, ih = ImageReader(img_path).getSize()
                w = A4[0] - 32 * mm
                parts = [Image(img_path, width=w, height=w * ih / iw)]
                if cap:
                    parts.append(Paragraph(inline(cap.group(1)), ParagraphStyle("cap", parent=base, fontSize=8.5, leading=11, textColor=colors.grey)))
                flow.append(KeepTogether(parts + [Spacer(1, 8)]))
        elif tag == "div" and "tip" in attrs:
            flow.append(Paragraph(inline(inner), styles["tip"]))
    doc = SimpleDocTemplate(path, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title="Panduan Fitur - AbbaYouth Devotion & Meditasi Firman")
    def footer(c, d):
        c.setFont("G", 8); c.setFillColor(colors.grey)
        c.drawRightString(A4[0] - 16 * mm, 9 * mm, "Panduan Fitur · devo-murex.vercel.app/guide · hal. %d" % d.page)
    doc.build(flow, onFirstPage=footer, onLaterPages=footer)


if __name__ == "__main__":
    build(sys.argv[1] if len(sys.argv) > 1 else "Panduan-Fitur-Devo.pdf")
