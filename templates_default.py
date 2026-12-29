"""Built-in templates that reproduce the original hard-coded designs."""
W = "#FFFFFF"
NAVY = "#204170"
INK = "#1A1A1A"
DW = 496.0709  # A4 width minus the AY page margins (2 cm + 1.5 cm)


def _t(id, x, y, w, h, **kw):
    return dict(type="text", id=id, x=x, y=y, w=w, h=h, **kw)


def ay():
    head = dict(font="HeadingFont", size=13, color=NAVY, align="right")
    quest = dict(font="BodyFont", size=10, leading=12, leftIndent=122, firstLineIndent=-12, align="justify")
    appl = dict(font="BodyFont", size=10, leading=12, leftIndent=12, firstLineIndent=-12, align="justify")
    body = dict(font="BodyFont", size=11, leading=11, spaceAfter=8, align="justify")
    box = [
        dict(kind="heading", text="PERTANYAAN PERENUNGAN", icon="icons/PP.png", icon_w=10, icon_h=15, split=0.7, style=head),
        dict(kind="numbered", bind="day.questions", style=quest),
        dict(kind="spacer", h=3),
        dict(kind="heading", text="KONTEKS", icon="icons/K.png", icon_w=16.72, icon_h=18.59, split=0.55, style=head),
        dict(kind="paragraphs", bind="day.context", style=body),
        dict(kind="spacer", h=6),
        dict(kind="heading", text="FIRMAN KRISTUS", icon="icons/FK.png", icon_w=14.41, icon_h=16.94, split=0.6, style=head),
        dict(kind="paragraphs", bind="day.firman_kristus", style=body),
        dict(kind="spacer", h=6),
        dict(kind="heading", text="APLIKASI", icon="icons/AP.png", icon_w=18.92, icon_h=17.93, split=0.55, style=head),
        dict(kind="numbered", bind="day.aplikasi", style=appl),
    ]
    b2 = dict(font="Body2Font", size=10, leading=12, color=W, align="justify")
    return {"version": 1, "name": "AY default", "division": "ay",
            "day": {"background": {"type": "image", "ref": "bg"}, "elements": [
        _t("date", 71.7, 34.4, 276.6, 18, bind="day.date", transform="upper", font="BodyFont", size=10, color=W, leftIndent=6, valign="middle"),
        _t("week", 374.3, 34.4, 178.4, 18, text="{week} | {month}", transform="upper", font="BodyFont", size=10, color=W, align="right", valign="middle"),
        _t("theme", 106.3, 72.4, 396.9, 50, bind="day.theme", transform="upper", font="TitleFont", size=25, leading=32, color=W,
           align="center", halign="center", valign="middle", pad=[20, 0, 10, 0]),
        _t("verse", 299.8, 122.4, 178.6, 25, bind="day.verse", transform="upper", font="BodyFont", size=12, color=W,
           align="center", halign="center", valign="middle", pad=[6, 0, 6, 0]),
        _t("key", 69.1, 167.4, 471.3, 58, bind="day.key_message", font="BodyFont", size=14, leading=18, color=W,
           align="center", halign="center", valign="middle", pad=[10, 4, 30, 5]),
        _t("m1", 155.9, 225.4, 396.9, 40, bind="day.m1", font="BodyFont", size=11, leading=13, color=W,
           align="justify", valign="top", pad=[6, 2, 6, 0]),
        dict(type="stack", id="content", x=56.7, y=270.4, w=DW, h=370, fit="area", pad=[6, 3, 6, 3], blocks=box),
        _t("m3", 134.8, 640.4, 169.9, 165, bind="day.m3", font="Body2Font", size=10, leading=12, color=W, spaceAfter=8,
           align="justify", halign="right", valign="top", pad=[6, 100, 20, 0]),
        dict(type="bullets", id="m4", x=398.0, y=640.4, w=154.8, h=165, bind="day.m4", font="Body2Font", size=10, leading=12,
             color=W, align="justify", halign="right", valign="top", pad=[6, 20, 0, 0]),
        _t("page", 62.7, 799.4, 484.1, 18, text="{page}", font="PageFont", size=15, leading=18, color=W, align="right"),
    ]}}


def umum():
    body = dict(font="BodyFont", size=14, leading=20, spaceAfter=10, align="justify", color=INK)
    sect = dict(font="BodyFont-Bold", size=15, leading=19, spaceBefore=12, spaceAfter=8, color=INK)
    blocks = [
        dict(kind="row", cells=[dict(image="icons/abbalove_logo.png", w=28, h=28, colw=36),
                                dict(text="{day.theme}", transform="upper", colw=0,
                                     style=dict(font="BodyFont-Bold", size=20, leading=24, color=INK))]),
        dict(kind="spacer", h=8), dict(kind="rule"), dict(kind="spacer", h=14),
        dict(kind="row", cells=[
            dict(text="{day.date}", transform="upper", frac=0.6, style=dict(font="BodyFont-Bold", size=14, leading=18, color=INK)),
            dict(text="{day.verse}", transform="upper", frac=0.4, style=dict(font="BodyFont-Bold", size=14, leading=18, color=INK, align="right"))]),
        dict(kind="spacer", h=16),
        dict(kind="label", text="KONTEKS", show_if="day.context", style=sect),
        dict(kind="paragraphs", bind="day.context", separate=True, show_if="day.context", style=body),
        dict(kind="label", text="FIRMAN KRISTUS", show_if="day.firman_kristus", style=sect),
        dict(kind="paragraphs", bind="day.firman_kristus", separate=True, show_if="day.firman_kristus", style=body),
        dict(kind="label", text="PERTANYAAN", show_if="day.questions", style=sect),
        dict(kind="numbered", bind="day.questions", show_if="day.questions",
             style=dict(font="BodyFont", size=14, leading=20, align="justify", color=INK, leftIndent=16.1, firstLineIndent=-16.1, spaceAfter=8)),
    ]
    return {"version": 1, "name": "Umum default", "division": "umum",
            "day": {"background": {"type": "color", "value": "#FFFFFF"}, "elements": [
        dict(type="stack", id="page", x=62.7, y=48.5, w=469.9, h=744.9, fit="steps", blocks=blocks)]}}
