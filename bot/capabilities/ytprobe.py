"""Is YouTube a total wall, or a per-video gate?

The runner got "Sign in to confirm you're not a bot" for one video and a clean
metadata read for another, so the wall is not total. This measures which player
clients get through and whether real audio bytes come down.

The link under test arrives in the dispatch payload, which is never echoed into
the log, and its id is masked in everything printed.
"""
import os
import subprocess
import time

PUBLIC = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
WORK = "/tmp/probe"


def _mask(text, secret):
    if secret:
        text = text.replace(secret, "<id>")
    return text


def _run(args, secret, timeout=180):
    t = time.time()
    r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    out = _mask((r.stdout or "").strip().splitlines()[-1] if r.stdout.strip() else "", secret)
    err = _mask((r.stderr or "").strip().splitlines()[-1] if r.stderr.strip() else "", secret)
    return r.returncode, int(time.time() - t), out, err


def run(payload):
    url = payload.get("probe_url") or ""
    vid = payload.get("probe_id") or ""
    os.makedirs(WORK, exist_ok=True)

    if url:
        for client in ("default", "android", "ios", "tv", "web_safari", "mweb"):
            extra = [] if client == "default" else ["--extractor-args", f"youtube:player_client={client}"]
            code, secs, out, err = _run(
                ["yt-dlp", "--simulate", "--no-warnings", "--socket-timeout", "20", *extra,
                 "-O", "%(title).30s|%(duration)s", url], vid)
            print(f"his link [{client}]: exit={code} {secs}s :: {(out if code == 0 else err)[:180]}", flush=True)
    else:
        print("his link: no probe_url in payload", flush=True)

    # does a video that passes the gate actually give audio bytes?
    target = os.path.join(WORK, "a.%(ext)s")
    code, secs, out, err = _run(
        ["yt-dlp", "--no-playlist", "--no-warnings", "--socket-timeout", "20",
         "-f", "bestaudio/best", "-o", target, PUBLIC], "")
    size = sum(os.path.getsize(os.path.join(WORK, n)) for n in os.listdir(WORK))
    print(f"public video audio download: exit={code} {secs}s bytes={size} :: {(out if code == 0 else err)[:160]}", flush=True)
    return 0
