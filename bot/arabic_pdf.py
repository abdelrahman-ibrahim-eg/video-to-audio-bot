"""The transcript page: Arabic that joins, reads in order, keeps English inline.

Two rules make it come out right, and both were learned the hard way:

1. Shape the letters (arabic_reshaper) so they join, then reorder with bidi.
2. Reorder only after the line has been cut. Reordering a whole paragraph and
   letting the layout engine wrap it reverses the lines, so every letter looks
   right and every sentence reads backwards.

English terms are left alone: they sit inside the Arabic line in Latin script,
in the place they were spoken.
"""
import os
import urllib.request

FONT_URL = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Regular.ttf"
FONT_BOLD = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Bold.ttf"


def fonts(work):
    regular = os.path.join(work, "Amiri-Regular.ttf")
    if not os.path.exists(regular):
        urllib.request.urlretrieve(FONT_URL, regular)
    bold = os.path.join(work, "Amiri-Bold.ttf")
    if not os.path.exists(bold):
        try:
            urllib.request.urlretrieve(FONT_BOLD, bold)
        except Exception:
            bold = None
    return regular, bold


def stamp(seconds):
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def build_pdf(segments, out_path, work, title, note=None, every=4):
    """segments: [{"start": seconds from the start of the lecture, "text": str}]"""
    from arabic_reshaper import reshape
    from bidi.algorithm import get_display
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    regular, bold = fonts(work)
    pdfmetrics.registerFont(TTFont("Amiri", regular))
    family = "Amiri"
    if bold:
        pdfmetrics.registerFont(TTFont("Amiri-Bold", bold))
        family = "Amiri-Bold"

    frame = A4[0] - 36 * mm
    body = ParagraphStyle("body", fontName="Amiri", fontSize=13.5, leading=21, alignment=TA_RIGHT)
    head = ParagraphStyle("head", fontName=family, fontSize=18, leading=26, alignment=TA_RIGHT)
    small = ParagraphStyle("small", fontName="Amiri", fontSize=9, leading=12,
                           alignment=TA_RIGHT, textColor=colors.HexColor("#808080"))
    foot = ParagraphStyle("foot", fontName="Amiri", fontSize=8, leading=10, alignment=TA_CENTER,
                          textColor=colors.HexColor("#999999"))

    def lines_for(text):
        words, out, cur = text.split(), [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if pdfmetrics.stringWidth(get_display(reshape(trial)), "Amiri", 13.5) <= frame or not cur:
                cur = trial
            else:
                out.append(cur)
                cur = w
        if cur:
            out.append(cur)
        return [get_display(reshape(line)) for line in out]

    def decorate(canvas, doc):
        canvas.saveState()
        canvas.setFont("Amiri", 8)
        canvas.setFillColor(colors.HexColor("#999999"))
        canvas.drawCentredString(A4[0] / 2, 10 * mm, str(doc.page))
        canvas.restoreState()

    doc = SimpleDocTemplate(out_path, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    flow = [Paragraph(get_display(reshape(title)), head), Spacer(1, 2 * mm)]
    if note:
        flow.append(Paragraph(get_display(reshape(note)), small))
    flow.append(Spacer(1, 4 * mm))

    kept = [s for s in segments if (s.get("text") or "").strip()]
    for i, seg in enumerate(kept):
        for line in lines_for(seg["text"].strip()):
            flow.append(Paragraph(line, body))
        if i % every == every - 1:
            flow.append(Paragraph(stamp(seg.get("start", 0)), small))
            flow.append(Spacer(1, 2.5 * mm))
    doc.build(flow, onFirstPage=decorate, onLaterPages=decorate)
