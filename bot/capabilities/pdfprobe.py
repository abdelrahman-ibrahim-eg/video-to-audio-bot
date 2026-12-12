"""Transcript -> an organised PDF, in Arabic, with the English terms intact.

Proves the rendering step on a slice of his lecture: same audio in, a PDF out,
plus the transcript kept as its own artifact so the summary can reuse it.
"""
import base64
import json
import os
import subprocess
import urllib.error
import urllib.request

from bot.telegram import Bot

MODEL = "@cf/openai/whisper-large-v3-turbo"
START = int(os.environ.get("SLICE_START", "1200"))
LENGTH = int(os.environ.get("SLICE_SECONDS", "180"))
FONT_URL = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Regular.ttf"
FONT_BOLD = "https://github.com/google/fonts/raw/main/ofl/amiri/Amiri-Bold.ttf"


def _font(work):
    path = os.path.join(work, "Amiri-Regular.ttf")
    if not os.path.exists(path):
        urllib.request.urlretrieve(FONT_URL, path)
    bold = os.path.join(work, "Amiri-Bold.ttf")
    if not os.path.exists(bold):
        try:
            urllib.request.urlretrieve(FONT_BOLD, bold)
        except Exception:
            bold = None
    return path, bold


def _transcribe(clip, cf, acc):
    audio = base64.b64encode(open(clip, "rb").read()).decode()
    body = json.dumps({"audio": audio}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}",
        data=body, headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read()).get("result") or {}


def _stamp(seconds):
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _pdf(res, out_path, work, title):
    """Arabic page: reshape for joining, then bidi per finished line.

    Ordering has to happen after the line is cut. Applying bidi to the whole
    paragraph and letting the layout engine wrap it reverses the lines, which
    reads as nonsense even though every letter is correct.
    """
    from arabic_reshaper import reshape
    from bidi.algorithm import get_display
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    regular, bold = _font(work)
    pdfmetrics.registerFont(TTFont("Amiri", regular))
    if bold:
        pdfmetrics.registerFont(TTFont("Amiri-Bold", bold))
    family = "Amiri-Bold" if bold else "Amiri"

    frame = A4[0] - 36 * mm
    body = ParagraphStyle("body", fontName="Amiri", fontSize=13.5, leading=21, alignment=TA_RIGHT)
    head = ParagraphStyle("head", fontName=family, fontSize=18, leading=26, alignment=TA_RIGHT)
    stamp_style = ParagraphStyle("stamp", fontName="Amiri", fontSize=9, leading=12,
                                 alignment=TA_RIGHT, textColor=colors.HexColor("#808080"))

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

    doc = SimpleDocTemplate(out_path, pagesize=A4, rightMargin=18 * mm, leftMargin=18 * mm,
                            topMargin=16 * mm, bottomMargin=16 * mm)
    flow = [Paragraph(get_display(reshape(title)), head), Spacer(1, 3 * mm)]
    segments = [s for s in (res.get("segments") or []) if (s.get("text") or "").strip()]
    for i, seg in enumerate(segments):
        for line in lines_for((seg.get("text") or "").strip()):
            flow.append(Paragraph(line, body))
        if i % 4 == 3:
            flow.append(Paragraph(_stamp(seg.get("start", 0) + START), stamp_style))
            flow.append(Spacer(1, 2.5 * mm))
    doc.build(flow)


def run(payload):
    cf = payload.get("cf_token") or ""
    acc = payload.get("cf_account") or ""
    bot = Bot.from_env()
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "asr")
    os.makedirs(work, exist_ok=True)

    src = bot.download_file("", work, chat_id=int(payload["chat_id"]), message_id=int(payload["message_id"]))
    clip = os.path.join(work, "clip.mp3")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(START), "-t", str(LENGTH),
                    "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", clip], check=True)

    res = _transcribe(clip, cf, acc)
    from bot import allowance
    allowance.record((res.get("usage") or {}).get("neurons"), note="speech diagnostic")
    print("asr ok:", bool(res.get("text")), "lang", (res.get("transcription_info") or {}).get("language"),
          "segments", len(res.get("segments") or []), flush=True)

    out_dir = os.path.join(os.environ.get("GITHUB_WORKSPACE", work), "out")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump({"source": {"start": START, "length": LENGTH}, "result": res}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "transcript.md"), "w", encoding="utf-8") as f:
        f.write(f"# Transcript ({_stamp(START)} + {LENGTH}s)\n\n")
        for seg in res.get("segments") or []:
            f.write(f"[{_stamp(seg.get('start', 0) + START)}] {seg.get('text', '').strip()}\n")

    pdf_path = os.path.join(out_dir, "transcript.pdf")
    _pdf(res, pdf_path, work, "تفريغ المحاضرة")
    print("pdf bytes", os.path.getsize(pdf_path), flush=True)
    return 0
