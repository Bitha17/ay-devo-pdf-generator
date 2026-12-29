# PDF design editor — plan

Goal: PDF designs are data, edited on the web (Canva-style), for both AY and Umum.
Decisions (user): full Canva-style editor; both divisions; admin AND contributors can
edit, but contributor changes are drafts the admin must approve; fix the 4.5 MB upload
cap first (done: images are shrunk in the browser, `static/admin.js`).

## Why this is feasible
`pdf.py` already builds each day page as fixed-height boxes with shrink-to-fit
(`KeepInFrame(mode="shrink")`), so a page is already "areas + components". Umum
(`pdf_umum.py`) is one flowing column that auto-scales to fit one page. Both can be
expressed as: a page background + a list of absolutely positioned elements.

## Template format (JSON, version 1)
Units are PDF points, origin top-left (editor and reportlab both convert from this).

```
{ "version": 1,
  "page": {"w": 595.28, "h": 841.89},
  "cover": {"source": "upload"},                  # page 1 = the uploaded cover image
  "day": {
    "background": {"type": "image", "ref": "bg"} # or {"type":"color","value":"#fff"} / none
    "elements": [ ELEMENT, ... ]                  # z-order = list order
  } }
```

ELEMENT (all have `id, type, x, y, w, h`):
- `text`   — `bind` (a field, e.g. `day.theme`) or static `text`; `font`, `size`,
  `leading`, `color`, `align`, `transform` (upper/none), `fit`.
- `stack`  — ordered sections inside one box (label + icon + paragraphs/numbered list),
  used for AY "Pertanyaan/Konteks/Firman Kristus/Aplikasi" and all of Umum's body.
- `bullets` — one bullet-box per line (AY m4).
- `image`  — `ref` (icon/logo/upload key). `rect` / `line` — plain shapes.

`fit` per element is the "fixed font size or fixed area" choice:
- `fixed-size`: font size is exact; text that overflows is clipped (editor warns).
- `fixed-area`: box is exact; text shrinks (min size configurable) until it fits.

Bound fields come from the existing parsed day dict (`date, theme, verse, key_message,
m1, m3, m4, context, firman_kristus, questions, aplikasi`) plus `week, month, page`.

## Storage
Turso tables: `pdf_templates(id, division, name, json, status, author, created_at,
approved_at)`; status = `live | draft | archived`. One `live` template per division.
Contributor edits create `draft` rows; admin approves (-> live, old live archived).
Each devotion's PDF is rendered with the template live at generation time, and the
template id is stored with it so history can be re-rendered.

## Build order
1. `render.py`: template -> PDF (reportlab canvas, wrapOn/drawOn, KeepInFrame).
   Default AY and Umum templates reproduce today's output. Verify by rasterising old and
   new PDFs with `pdftoppm` for all 34 existing devotions and diffing pages.
   Keep `pdf.py`/`pdf_umum.py` as fallback until the diff is clean.
2. Admin API + storage for templates, preview endpoint (`/admin/design/<id>/preview`
   renders a sample day to PDF), fonts list from `fonts/`.
3. Editor UI (`/admin/design`): canvas on a pt-based coordinate system, drag/resize
   handles, inline text edit, properties panel (font, size, color, fit, bind), layers
   list, add/remove elements, undo/redo, snap + guides, zoom, background/image upload
   (through the shrinker), live PDF preview. Library: Konva (small, no build step via CDN
   or vendored file in `static/`).
4. Contributor drafts + admin approval queue.
5. Redeploy to Vercel; test on live data. Preview renders must stay under the function
   time limit; large images already shrunk.

## Risks
- Parity: AY's flow-derived positions must be measured, then matched by eye + diff.
- Editor font metrics: browser text must match reportlab wrapping; use the same TTFs
  (served from `/static/fonts` via @font-face) and leave a small safety margin.
- Free-hosting limits: preview renders run in a function (60 s cap); keep templates small.

## Progress
- [x] `render.py` + `templates_default.py` (AY, Umum). Verified against the old renderers on all
  34 existing devotions: same page counts, worst page differs by 2.5% of pixels (text offsets),
  Umum <= 0.35%. Compare script lives in the session scratchpad (old PDF vs new PDF via pdftoppm).
- [x] app.py now builds PDFs via pdfgen.build_pdf (live DB template or built-in default; falls back to pdf.py / pdf_umum.py on error). Table `pdf_templates` + db helpers added.

## What the Canva original ("Devotion 2026", 95 pages) tells us
- Day pages use DIFFERENT backgrounds per devotion (blue/teal sky page vs the green-hills one):
  the editor needs a per-devotion background choice, not only one global bg.
- Date line carries an event note ("Minggu, 30 Agustus 2026 | Retreat tim PW"): add an optional
  `day.note` field to the data model and a text element that can show it.
