"""Whole lecture -> one transcript, then a PDF that can be read.

The transcript is the artifact everything else reuses: the summary reads it,
the spoken version reads it, and the PDF is only a view of it.

An hour-long lecture does not fit one speech-to-text call, so the audio is cut
into windows. Two things make the seams invisible:

* cuts land on silence where the recording has any, so a word is not split;
* windows overlap, and the overlap is transcribed only once, by the later
  window, which has the fuller sentence.

Timestamps are absolute seconds from the start of the lecture, so the text runs
as one continuous count instead of restarting every window.
"""
import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request

from bot.arabic_pdf import build_pdf, stamp
from bot.telegram import Bot

MODEL = "@cf/openai/whisper-large-v3-turbo"
WINDOW = 240      # seconds of audio per call
OVERLAP = 5       # extra seconds each window carries for context
SILENCE = 25      # how far a cut may slide to land on a pause
KEEP_EXTRA = set("\u2014\u2013\u2026\u2019\u2018\u201c\u201d")


def clean(text):
    """Drop characters from scripts this lecture never uses.

    Whisper occasionally hallucinates a word in Cyrillic, Chinese or Hebrew on a
    stretch it cannot hear. Those are not his lecturer's words, and the Arabic
    font has no glyphs for them, so they land on the page as empty boxes. Remove
    the stray letters, keep everything Arabic and Latin, and say how often it
    happened instead of doing it silently.
    """
    kept, dropped = [], 0
    for ch in text:
        o = ord(ch)
        if (o < 128 or 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F
                or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF or ch in KEEP_EXTRA):
            kept.append(ch)
        else:
            dropped += 1
    return " ".join("".join(kept).split()), dropped


def _duration(path):
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", proc.stderr or "")
    if not m:
        raise RuntimeError("could not read the duration")
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def _pauses(audio):
    """Ends of detected silences, in seconds. Empty list when the recording is dense."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", audio, "-af", "silencedetect=noise=-32dB:d=0.35", "-f", "null", "-"],
        capture_output=True, text=True)
    return [float(x) for x in re.findall(r"silence_end: (\d+\.?\d*)", proc.stderr or "")]


def _plan(duration, pauses, limit):
    starts = [0.0]
    while starts[-1] + WINDOW < min(duration, limit) - 20:
        target = starts[-1] + WINDOW
        near = [p for p in pauses if abs(p - target) <= SILENCE and p > starts[-1] + 90]
        starts.append(min(near, key=lambda p: abs(p - target)) if near else target)
    return starts


def _transcribe(clip, cf, acc):
    audio = base64.b64encode(open(clip, "rb").read()).decode()
    body = json.dumps({"audio": audio}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}",
        data=body, headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read()).get("result") or {}


def run(payload):
    cf = payload.get("cf_token") or ""
    acc = payload.get("cf_account") or ""
    limit = float(payload.get("minutes") or 0) * 60  # probe runs stop early
    bot = Bot.from_env()
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "tr")
    os.makedirs(work, exist_ok=True)

    src = bot.download_file("", work, chat_id=int(payload["chat_id"]), message_id=int(payload["message_id"]))
    print("downloaded", os.path.getsize(src), "bytes", flush=True)
    total = _duration(src)
    print("duration", round(total, 1), "s", flush=True)

    audio = os.path.join(work, "lecture.mp3")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", audio], check=True)
    print("audio", os.path.getsize(audio), "bytes", flush=True)

    starts = _plan(total, _pauses(audio), limit or total)
    print("windows", len(starts), flush=True)

    segments, langs, neurons, stray = [], [], 0, 0
    for i, start in enumerate(starts):
        length = min(WINDOW + OVERLAP, total - start)
        clip = os.path.join(work, f"part{i}.mp3")
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}",
                        "-t", f"{length:.2f}", "-i", audio, clip], check=True)
        try:
            res = _transcribe(clip, cf, acc)
        except urllib.error.HTTPError as e:
            print("window", i, "http", e.code, e.read()[:200].decode("utf-8", "replace"), flush=True)
            return 1
        info = res.get("transcription_info") or {}
        langs.append(info.get("language"))
        neurons += (res.get("usage") or {}).get("neurons") or 0
        # The overlap belongs to the next window: it hears that sentence whole.
        # The cut is where the next window actually begins, not where this one
        # nominally ends: the cut slides onto a pause, so the two can differ by
        # seconds, and using the nominal end transcribes that gap twice.
        keep_until = starts[i + 1] if i < len(starts) - 1 else total
        got = 0
        for seg in res.get("segments") or []:
            text, lost = clean((seg.get("text") or "").strip())
            if lost:
                stray += 1
            at = start + float(seg.get("start") or 0)
            if not text or at >= keep_until:
                continue
            segments.append({"start": round(at, 2), "text": text})
            got += 1
        print("window", i, "at", stamp(start), "kept", got, "of", len(res.get("segments") or []), flush=True)

    segments.sort(key=lambda s: s["start"])
    print("segments", len(segments), "neurons", round(neurons, 1), "lang", max(set(langs), key=langs.count),
          "stray-script segments cleaned", stray, flush=True)

    out = os.path.join(os.environ.get("GITHUB_WORKSPACE", work), "out")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump({"language": max(set(langs), key=langs.count), "duration": round(total, 1),
                   "window": WINDOW, "overlap": OVERLAP, "windows": len(starts),
                   "neurons": round(neurons, 1), "segments": segments}, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, "transcript.md"), "w", encoding="utf-8") as f:
        f.write(f"# Transcript ({stamp(total)})\n\n")
        for seg in segments:
            f.write(f"[{stamp(seg['start'])}] {seg['text']}\n")

    note = f"مدة المحاضرة {stamp(total)} — {len(segments)} مقطع"
    build_pdf(segments, os.path.join(out, "transcript.pdf"), work, "تفريغ المحاضرة", note)
    print("pdf bytes", os.path.getsize(os.path.join(out, "transcript.pdf")), flush=True)
    return 0
