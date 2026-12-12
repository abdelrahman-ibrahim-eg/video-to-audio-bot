"""How does free Arabic speech-to-text actually sound on his lecture?

Takes a slice out of the middle of the video he sent, sends it to Cloudflare's
free Workers AI Whisper, and prints what comes back. Evidence only: it sends
nothing to him and prints no identifiers.
"""
import base64
import json
import os
import subprocess
import urllib.error
import urllib.request

from bot.telegram import Bot

MODEL = "@cf/openai/whisper-large-v3-turbo"
START = int(os.environ.get("SLICE_START", "1200"))  # seconds into the video
LENGTH = int(os.environ.get("SLICE_SECONDS", "180"))


def run(payload):
    cf = payload.get("cf_token") or ""
    acc = payload.get("cf_account") or ""
    bot = Bot.from_env()
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "asr")
    os.makedirs(work, exist_ok=True)

    src = bot.download_file("", work, chat_id=int(payload["chat_id"]), message_id=int(payload["message_id"]))
    print("downloaded", os.path.getsize(src), "bytes", flush=True)

    clip = os.path.join(work, "clip.mp3")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(START), "-t", str(LENGTH),
         "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k", clip],
        check=True)
    print("clip", os.path.getsize(clip), "bytes,", LENGTH, "s from", START, "s", flush=True)

    audio = base64.b64encode(open(clip, "rb").read()).decode()
    body = json.dumps({"audio": audio}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}",
        data=body, headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.loads(r.read())
    except urllib.error.HTTPError as e:
        print("asr http error", e.code, "(body withheld: this log is public)", flush=True)
        return 1
    except Exception as e:
        print("asr failed", type(e).__name__, str(e)[:200], flush=True)
        return 1

    res = data.get("result") or {}
    from bot import allowance
    allowance.record((res.get("usage") or {}).get("neurons"), note="speech diagnostic")
    # This log is public. What matters here is whether words came back and how
    # many, never the words themselves: they are his lecture.
    text = res.get("text") or ""
    segments = res.get("segments") or []
    print("success", data.get("success"), "lang", (res.get("transcription_info") or {}).get("language"),
          "duration", (res.get("transcription_info") or {}).get("duration"), flush=True)
    print("neurons", (res.get("usage") or {}).get("neurons"), flush=True)
    print("text chars", len(text), "| segments", len(segments),
          "| first segment at", (segments[0].get("start") if segments else None),
          "| longest segment chars", max((len(x.get("text") or "") for x in segments), default=0), flush=True)
    return 0
