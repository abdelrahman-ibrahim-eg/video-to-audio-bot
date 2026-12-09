"""The written summary, read out loud in Egyptian Arabic.

The voice comes from Microsoft's Edge speech service: no key, no card, and the
Egyptian Arabic voices are the best free ones there are. It is an unofficial
endpoint, so it is treated as something that may stop answering: the service
sometimes closes a request without sending any audio at all, which is why every
line is tried a few times, and why this raises instead of half-succeeding. The
caller still has the written summary to send, so a dead voice never costs him
the summary.
"""
import asyncio
import concurrent.futures
import os
import subprocess
import time

VOICES = ["ar-EG-ShakirNeural", "ar-EG-SalmaNeural"]  # same voice, other one as a stand-in
RATE = "+8%"      # he listens while walking between shifts
ATTEMPT = 60      # seconds for one attempt, then try again
DEADLINE = 240    # seconds for the whole line before giving up
MAX_CHARS = 4500  # a spoken version longer than this is not a summary any more


def _synth(text, out_mp3, voice):
    import edge_tts

    async def run():
        await edge_tts.Communicate(text, voice, rate=RATE).save(out_mp3)

    asyncio.run(run())


def _duration(path):
    import re
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, text=True)
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", proc.stderr or "")
    if not m:
        return 0.0
    h, mnt, s = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(s)


def _fit(text):
    text = " ".join((text or "").split())
    if len(text) <= MAX_CHARS:
        return text
    cut = max(text.rfind(". ", 0, MAX_CHARS), text.rfind("؟ ", 0, MAX_CHARS))
    return text[:cut + 1] if cut > MAX_CHARS * 0.6 else text[:MAX_CHARS]


def speak(text, work):
    """Summary text -> a speech-sized audio file. Returns (path, seconds).

    Opus in Ogg, mono, the same shape as the lecture audio, so it plays in
    Telegram like a voice note and stays small.
    """
    text = _fit(text)
    if not text:
        raise ValueError("nothing to say")
    os.makedirs(work, exist_ok=True)
    mp3 = os.path.join(work, "spoken.mp3")
    out = os.path.join(work, "spoken.ogg")
    started, errors = time.time(), []
    for voice in VOICES:
        for attempt in range(2):
            if time.time() - started > DEADLINE:
                break
            try:
                if os.path.exists(mp3):
                    os.remove(mp3)
                # The speech service is a network call that has hung and has
                # dropped mid-line: bound each attempt so one stuck socket
                # cannot hold the whole job.
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    pool.submit(_synth, text, mp3, voice).result(timeout=ATTEMPT)
                if not os.path.exists(mp3) or os.path.getsize(mp3) < 1000:
                    raise RuntimeError("no audio came back")
                break
            except Exception as e:
                errors.append(f"{voice}: {type(e).__name__}")
                print("voice attempt failed:", voice, type(e).__name__, flush=True)
                time.sleep(2)
        if os.path.exists(mp3) and os.path.getsize(mp3) >= 1000:
            break
    if not os.path.exists(mp3) or os.path.getsize(mp3) < 1000:
        raise RuntimeError("the voice service did not answer: " + ", ".join(errors[-4:]))
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", mp3,
                    "-ac", "1", "-c:a", "libopus", "-b:a", "24k", "-vbr", "off",
                    "-application", "voip", out], check=True)
    seconds = _duration(out)
    print("spoken version", os.path.getsize(out), "bytes", int(seconds), "s", flush=True)
    return out, seconds
