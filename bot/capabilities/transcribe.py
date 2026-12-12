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
import time
import urllib.error
import urllib.request

from bot.arabic_pdf import build_pdf, stamp
from bot.telegram import Bot

MODEL = "@cf/openai/whisper-large-v3-turbo"
WINDOW = 240      # seconds of audio per call
OVERLAP = 5       # extra seconds each window carries for context
SILENCE = 25      # how far a cut may slide to land on a pause
KEEP_EXTRA = set("\u2014\u2013\u2026\u2019\u2018\u201c\u201d")
# The job itself is killed at sixty minutes. A window takes about forty-five
# seconds, so this is how much transcribing fits with room left to build the PDF,
# send it, summarise and speak: past it the run stops on purpose, keeps what it
# heard, and says so, instead of dying at the wall with nothing saved.
BUDGET = 40 * 60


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


def error_message(e):
    """What a failed call said, without the raw body: a service is free to echo
    the request back in an error, and the request carries his lecture."""
    try:
        body = e.read()[:2000].decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        data = json.loads(body)
    except Exception:
        return "(no message)"
    errors = data.get("errors") or []
    if isinstance(errors, list) and errors:
        first = errors[0] or {}
        return str(first.get("message") or "")[:200]
    return str(data.get("message") or data.get("error") or "")[:200]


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


def _allowance_error(e):
    """True when a call failed because the free allowance is spent.

    The service words it a few ways, and a 429 covers the rest. Anything else is
    a real failure: it stops the run the same way, but it is reported as itself.
    """
    if not isinstance(e, urllib.error.HTTPError):
        return False
    if e.code in (429, 402):
        return True
    message = error_message(e).lower()
    return "allocation" in message or "quota" in message


def _time_up(deadline):
    """True when there is no time left to start another window."""
    return deadline is not None and time.time() > deadline


# Spelling context, not transcription content. Keep this list short enough for
# Whisper's initial context; never treat a prompted name as independently verified.
NAME_HINTS = (
    "Metformin, Gliclazide, Glimepiride, Glibenclamide, Sitagliptin, Vildagliptin, "
    "Linagliptin, Saxagliptin, Empagliflozin, Dapagliflozin, Canagliflozin, Pioglitazone, "
    "Insulin, Amlodipine, Atorvastatin, Rosuvastatin, Simvastatin, Omeprazole, "
    "Pantoprazole, Esomeprazole, Captopril, Enalapril, Lisinopril, Losartan, Valsartan, "
    "Bisoprolol, Furosemide, Hydrochlorothiazide, Spironolactone, Amoxicillin"
)


def _transcribe(clip, cf, acc, *, use_hints=True):
    audio = base64.b64encode(open(clip, "rb").read()).decode()
    options = {"audio": audio}
    if use_hints:
        options.update(language="ar", condition_on_previous_text=False,
                       prompt="محاضرة صيدلة بالمصري. تهجئة أسماء أدوية محتملة: " + NAME_HINTS)
    body = json.dumps(options).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}",
        data=body, headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read()).get("result") or {}


def lecture(src, work, cf, acc, limit=0, deadline=None):
    """Whole recording -> segments with absolute timestamps, plus the numbers
    worth knowing about the run. This is the one artifact every later step reads.

    It stops early for three reasons and never throws the work away: the free
    allowance ran out, the time budget ran out, or a window failed. Whichever it
    was is returned as stop, so the caller can tell him what he got and what is
    missing.
    """
    deadline = time.time() + BUDGET if deadline is None else deadline
    total = _duration(src)
    print("duration", round(total, 1), "s", flush=True)

    audio = os.path.join(work, "lecture.mp3")
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", audio], check=True)
    print("audio", os.path.getsize(audio), "bytes", flush=True)

    starts = _plan(total, _pauses(audio), limit or total)
    print("windows", len(starts), flush=True)

    segments, langs, neurons, stray = [], [], 0, 0
    stop, done = "complete", 0
    for i, start in enumerate(starts):
        if _time_up(deadline):
            print("time budget spent at window", i, "of", len(starts), flush=True)
            stop = "time"
            break
        length = min(WINDOW + OVERLAP, total - start)
        clip = os.path.join(work, f"part{i}.mp3")
        try:
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}",
                            "-t", f"{length:.2f}", "-i", audio, clip], check=True)
            res = _transcribe(clip, cf, acc)
        except urllib.error.HTTPError as e:
            message = error_message(e)
            print("window", i, "http", e.code, message, flush=True)
            if _allowance_error(e):
                # Out of allowance halfway through. Keep what was heard and say
                # so: a lecture in two parts beats a lecture thrown away.
                print("allowance ran out at window", i, "of", len(starts), flush=True)
                stop = "quota"
            else:
                stop = "error"
            break
        except Exception as e:
            # A dropped connection, a bad clip, an answer that is not JSON: same
            # rule as a spent allowance. What was heard is kept and sent.
            print("window", i, "failed:", type(e).__name__, str(e)[:120], flush=True)
            stop = "error"
            break
        info = res.get("transcription_info") or {}
        langs.append(info.get("language"))
        neurons += (res.get("usage") or {}).get("neurons") or 0
        # The overlap belongs to the next window: it hears that sentence whole.
        # The cut is where the next window actually begins, not where this one
        # nominally ends: the cut slides onto a pause, so the two can differ by
        # seconds, and using the nominal end transcribes that gap twice.
        keep_until = starts[i + 1] if i < len(starts) - 1 else total
        done = i + 1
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
    # A join that transcribed the same seconds twice shows up as a phrase repeated
    # within a few seconds. This log is public, so it says where and how long, and
    # never what was said: the words of his lecture are not ours to publish.
    repeats = [(round(a["start"], 1), round(b["start"] - a["start"], 2), len(b["text"]))
               for a, b in zip(segments, segments[1:])
               if b["start"] - a["start"] < 6 and a["text"].strip() == b["text"].strip()]
    print("repeated-phrase joins:", len(repeats), "at (start, gap, chars):", repeats[:5], flush=True)
    language = max(set(langs), key=langs.count) if langs else "ar"
    print("segments", len(segments), "neurons", round(neurons, 1), "lang", language,
          "stray-script segments cleaned", stray, flush=True)
    return {"language": language, "duration": round(total, 1), "window": WINDOW, "overlap": OVERLAP,
            "windows": len(starts), "windows_done": done, "partial": stop != "complete",
            "stop": stop, "neurons": round(neurons, 1), "stray": stray, "segments": segments}


def write_outputs(data, out_dir, work, title="تفريغ المحاضرة", review_note=""):
    """One transcript, three views of it: json for the next step, markdown for
    reading, pdf for him. Nothing here re-reads the audio."""
    os.makedirs(out_dir, exist_ok=True)
    segments = data["segments"]
    with open(os.path.join(out_dir, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    with open(os.path.join(out_dir, "transcript.md"), "w", encoding="utf-8") as f:
        f.write(f"# Transcript ({stamp(data['duration'])})\n\n")
        for seg in segments:
            f.write(f"[{stamp(seg['start'])}] {seg['text']}\n")
    pdf_path = os.path.join(out_dir, "transcript.pdf")
    if data.get("partial"):
        covered = segments[-1]["start"] if segments else 0
        why = {"quota": "الباقي لما الحصة المجانية ترجع.",
               "time": "الباقي محتاج جلسة تانية.",
               "error": "الباقي محتاج محاولة تانية."}.get(data.get("stop") or "quota", "")
        note = (f"الجزء الأول — لحد {stamp(covered)} من {stamp(data['duration'])} — "
                f"{len(segments)} مقطع. {why}")
    else:
        note = f"مدة المحاضرة {stamp(data['duration'])} — {len(segments)} مقطع"
    if review_note:
        note += " | " + review_note
    build_pdf(segments, pdf_path, work, title, note)
    print("pdf bytes", os.path.getsize(pdf_path), flush=True)
    return {"json": os.path.join(out_dir, "transcript.json"),
            "md": os.path.join(out_dir, "transcript.md"), "pdf": pdf_path}


def run(payload):
    cf = payload.get("cf_token") or os.environ.get("CF_API_TOKEN", "")
    acc = payload.get("cf_account") or os.environ.get("CF_ACCOUNT_ID", "")
    limit = float(payload.get("minutes") or 0) * 60  # probe runs stop early
    bot = Bot.from_env()
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "tr")
    os.makedirs(work, exist_ok=True)

    src = bot.download_file("", work, chat_id=int(payload["chat_id"]), message_id=int(payload["message_id"]))
    print("downloaded", os.path.getsize(src), "bytes", flush=True)
    data = lecture(src, work, cf, acc, limit)
    from bot import allowance
    allowance.record(data.get("neurons"), note="transcription probe")
    write_outputs(data, os.path.join(os.environ.get("GITHUB_WORKSPACE", work), "out"), work)
    return 0
