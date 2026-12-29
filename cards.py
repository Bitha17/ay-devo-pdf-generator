"""Square share cards (PNG) for a devotion day: theme + verse on a plain brand card."""
import io
import os
import textwrap

from PIL import Image, ImageDraw, ImageFont

BASE = os.path.dirname(os.path.abspath(__file__))
SIZE = 1080
COLORS = {"ay": ("#1F2A44", "#F5E9D3", "#E8B04A"), "umum": ("#2B3A2F", "#F4F1E8", "#C9B26B")}


def _font(rel, size):
    return ImageFont.truetype(os.path.join(BASE, "fonts", rel), size)


def _wrap(draw, text, font, width):
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _fit(draw, text, rel, start, minimum, width, max_lines):
    size = start
    while True:
        font = _font(rel, size)
        lines = _wrap(draw, text, font, width)
        if len(lines) <= max_lines or size <= minimum:
            return font, lines[:max_lines]
        size -= 4


def day_card(division, day, label="", verse_text=""):
    bg, fg, accent = COLORS.get(division, COLORS["ay"])
    img = Image.new("RGB", (SIZE, SIZE), bg)
    d = ImageDraw.Draw(img)
    pad = 100
    inner = SIZE - 2 * pad
    d.rectangle([pad, pad, pad + 90, pad + 8], fill=accent)
    small = _font("Outfit/Outfit-SemiBold.ttf", 34)
    d.text((pad, pad + 40), (label or ("AbbaYouth Devotion" if division == "ay" else "Meditasi Firman")).upper(), font=small, fill=accent)
    y = pad + 150
    theme = (day.get("theme") or "").strip()
    if theme:
        font, lines = _fit(d, theme, "PoynterOldStyle/PoynterOldstyleText-Roman.ttf", 84, 48, inner, 4)
        for ln in lines:
            d.text((pad, y), ln, font=font, fill=fg)
            y += int(font.size * 1.18)
        y += 40
    verse = (day.get("verse") or "").strip()
    body = verse_text.strip()
    if len(body) > 420:
        body = body[:417].rsplit(" ", 1)[0] + "…"
    if body:
        font, lines = _fit(d, "“" + body + "”", "Outfit/Outfit-Regular.ttf", 44, 26, inner, 9)
        for ln in lines:
            d.text((pad, y), ln, font=font, fill=fg)
            y += int(font.size * 1.35)
        y += 20
        d.text((pad, y), "— " + verse, font=_font("Outfit/Outfit-SemiBold.ttf", 36), fill=accent)
    elif verse:
        font, lines = _fit(d, verse, "Outfit/Outfit-Regular.ttf", 44, 28, inner, 7)
        for ln in lines:
            d.text((pad, y), ln, font=font, fill=fg)
            y += int(font.size * 1.35)
    foot = _font("Outfit/Outfit-Regular.ttf", 30)
    date_str = (day.get("date") or "").strip()
    if date_str:
        d.text((pad, SIZE - pad - 30), date_str, font=foot, fill=accent)
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
