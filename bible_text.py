"""Server-side verse text lookup (same source as static/bible.js: bible.sonnylab.com)."""
import functools
import json
import re
import urllib.request

API = "https://bible.sonnylab.com/"
BOOK_TOKEN = {
    "1 samuel": "1Sam", "2 samuel": "2Sam", "1 raja-raja": "1Raj", "2 raja-raja": "2Raj",
    "1 tawarikh": "1Taw", "2 tawarikh": "2Taw", "kidung agung": "Kid", "kisah para rasul": "Kis",
    "kisah rasul": "Kis", "1 korintus": "1Kor", "2 korintus": "2Kor", "1 tesalonika": "1Tes",
    "2 tesalonika": "2Tes", "1 timotius": "1Tim", "2 timotius": "2Tim", "1 petrus": "1Ptr",
    "2 petrus": "2Ptr", "1 yohanes": "1Yoh", "2 yohanes": "2Yoh", "3 yohanes": "3Yoh",
}


def parse_verse_spec(spec):
    wanted = []
    for part in spec.split(","):
        m = re.match(r"^(\d+)[a-d]?(?:[-–](\d+)[a-d]?)?$", re.sub(r"\s+", "", part), re.I)
        if m:
            a = int(m.group(1))
            b = int(m.group(2) or a)
            wanted += range(a, min(b, a + 60) + 1)
    return wanted


def parse_refs(raw):
    """[(book, chapter, [verses])] for 'Yunus 1:1-2; Keluaran 3:10'."""
    raw = re.sub(r"\s*&\s*", ";", raw)
    raw = re.sub(r"\s+dan\s+", ";", raw, flags=re.I)
    refs = []
    for seg in raw.split(";"):
        for piece in re.split(r",(?=\s*[A-Za-z])", seg):
            m = re.match(r"^(.+?)\s+(\d+):([0-9a-dA-D,\s–-]+)$", piece.strip())
            if m and parse_verse_spec(m.group(3)):
                refs.append((m.group(1).strip(), int(m.group(2)), parse_verse_spec(m.group(3))))
    return refs


@functools.lru_cache(maxsize=256)
def _chapter(token, chapter, version="tb"):
    query = '{passages(version: %s, book: "%s", chapter: %d){verses{verse type content}}}' % (
        version, token.replace('"', ""), chapter)
    req = urllib.request.Request(API, json.dumps({"query": query}).encode(),
                                 {"Content-Type": "application/json", "User-Agent": "devo-app"})
    with urllib.request.urlopen(req, timeout=4) as resp:
        data = json.load(resp)
    verses = ((data.get("data") or {}).get("passages") or {}).get("verses") or []
    out = {v["verse"]: v["content"] for v in verses if v.get("verse", 0) > 0}
    if not out:
        raise ValueError("not found")
    return out


def verse_text(reference, version="tb", limit=1):
    """Text of the first `limit` references, or '' if it can't be fetched."""
    parts = []
    try:
        for book, chapter, verses in parse_refs(reference)[:limit]:
            token = BOOK_TOKEN.get(re.sub(r"\s+", " ", book.lower()), book)
            ch = _chapter(token, chapter, version)
            parts.append(" ".join(re.sub(r"\s+", " ", ch[v]).strip() for v in verses if v in ch))
    except Exception:
        return ""
    return " ".join(p for p in parts if p)


def _verse_set(reference):
    return {(b.lower(), c, v) for b, c, vs in parse_refs(reference or "") for v in vs}


def refs_overlap(a, b):
    """True if two reference strings share at least one verse (same book and chapter)."""
    return bool(_verse_set(a) & _verse_set(b))


def previous_uses(devs, reference, limit=4):
    """[(devotion, day)] where a day's verse overlaps `reference`; newest first as given."""
    mine = _verse_set(reference)
    if not mine:
        return []
    out = []
    for dev in devs:
        for day in (dev.get("data") or {}).get("days", []):
            if mine & _verse_set(day.get("verse")):
                out.append((dev, day))
                break
        if len(out) >= limit:
            break
    return out
