"""Second relay pass, with the list servers that failed on SSL out of the way.

First pass could not load the cobalt instance list (self-signed cert) and got
one invidious instance that timed out, so nothing was really tested. This pass
uses a hardcoded candidate list and two different YouTube videos, so "video
unavailable" cannot be mistaken for "our IP is blocked".
"""
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

VIDEOS = [
    ("zoo", "https://www.youtube.com/watch?v=jNQXAC9IVRw", "jNQXAC9IVRw"),
    ("rick", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
]
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"
COBALT = [
    "https://api.cobalt.tools",
    "https://cobalt-api.kwiatekmiki.com",
    "https://cobalt-backend.canine.tools",
    "https://cobalt-api.ayo.tf",
    "https://co.eepy.today",
    "https://cobalt.aeong.one",
    "https://api.cobalt.best",
]
INVIDIOUS = [
    "https://yewtu.be",
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://yt.artemislena.eu",
    "https://invidious.f5.si",
    "https://inv.tux.pizza",
    "https://invidious.privacyredirect.com",
]
PIPED = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://api.piped.private.coffee",
    "https://pipedapi.drgns.space",
    "https://pipedapi.reallyaweso.me",
]
LAX = ssl.create_default_context()
LAX.check_hostname = False
LAX.verify_mode = ssl.CERT_NONE


def _say(tag, text):
    print(f"{tag}: {text}"[:400], flush=True)


def _req(url, data=None, headers=None, timeout=20, ctx=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return r.status, dict(r.headers), r.read(300_000)


def _json(url, data=None, headers=None, timeout=20, ctx=None):
    s, h, b = _req(url, data=data, headers=headers, timeout=timeout, ctx=ctx)
    return s, h, json.loads(b.decode("utf-8", "replace"))


def yt_dlp_plain():
    import subprocess
    for name, url, _ in VIDEOS:
        t = time.time()
        r = subprocess.run(["yt-dlp", "--simulate", "--no-warnings", "--socket-timeout", "20",
                            "-O", "%(title).30s", url], capture_output=True, text=True, timeout=150)
        last = (r.stderr.strip().splitlines() or [""])[-1][:200]
        _say(f"yt-dlp[{name}]", f"exit={r.returncode} {int(time.time()-t)}s :: "
             + ((r.stdout.strip() or "") if r.returncode == 0 else last))


def cobalt_probe(api):
    body = json.dumps({"url": VIDEOS[0][1], "downloadMode": "audio", "audioFormat": "mp3"}).encode()
    t = time.time()
    try:
        s, h, j = _json(api + "/", data=body,
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                        timeout=25, ctx=LAX)
        st = j.get("status")
        if st in ("tunnel", "redirect"):
            link = j.get("url") or ""
            try:
                s2, h2, b = _req(link, headers={"Range": "bytes=0-200000"}, timeout=40, ctx=LAX)
                _say(f"cobalt[{api}]", f"status={st} media HTTP {s2} {h2.get('Content-Type')} {len(b)}B "
                     f"{int(time.time()-t)}s :: WORKS")
            except Exception as e:
                _say(f"cobalt[{api}]", f"status={st} media fetch failed {e!r}")
        else:
            _say(f"cobalt[{api}]", f"HTTP {s} status={st} error={json.dumps(j.get('error'))[:180]} {int(time.time()-t)}s")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(300).decode("utf-8", "replace")
        except Exception:
            pass
        _say(f"cobalt[{api}]", f"HTTPError {e.code} retry-after={e.headers.get('Retry-After')} "
             f"{int(time.time()-t)}s :: {detail[:180]}")
    except Exception as e:
        _say(f"cobalt[{api}]", f"failed {int(time.time()-t)}s {e!r}")


def invidious_probe(base):
    t = time.time()
    try:
        s, h, j = _json(f"{base}/api/v1/videos/{VIDEOS[0][2]}?fields=title,adaptiveFormats,formatStreams",
                        timeout=20, ctx=LAX)
        fmts = (j.get("adaptiveFormats") or []) + (j.get("formatStreams") or [])
        audio = [f for f in fmts if str(f.get("type", "")).startswith("audio")]
        if not audio:
            _say(f"invidious[{base}]", f"HTTP {s} no audio formats {int(time.time()-t)}s")
            return
        url = audio[0].get("url") or ""
        if not url:
            _say(f"invidious[{base}]", f"HTTP {s} audio without url {int(time.time()-t)}s")
            return
        s2, h2, b = _req(url, headers={"Range": "bytes=0-200000"}, timeout=40, ctx=LAX)
        _say(f"invidious[{base}]", f"media HTTP {s2} {h2.get('Content-Type')} {len(b)}B "
             f"{int(time.time()-t)}s :: WORKS")
    except urllib.error.HTTPError as e:
        _say(f"invidious[{base}]", f"HTTPError {e.code} {int(time.time()-t)}s")
    except Exception as e:
        _say(f"invidious[{base}]", f"failed {int(time.time()-t)}s {e!r}")


def piped_probe(base):
    t = time.time()
    try:
        s, h, j = _json(f"{base}/streams/{VIDEOS[0][2]}", timeout=20, ctx=LAX)
        audio = j.get("audioStreams") or []
        if not audio:
            _say(f"piped[{base}]", f"HTTP {s} no audioStreams {int(time.time()-t)}s")
            return
        s2, h2, b = _req(audio[0].get("url") or "", headers={"Range": "bytes=0-200000"}, timeout=40, ctx=LAX)
        _say(f"piped[{base}]", f"media HTTP {s2} {h2.get('Content-Type')} {len(b)}B "
             f"{int(time.time()-t)}s :: WORKS")
    except urllib.error.HTTPError as e:
        _say(f"piped[{base}]", f"HTTPError {e.code} {int(time.time()-t)}s")
    except Exception as e:
        _say(f"piped[{base}]", f"failed {int(time.time()-t)}s {e!r}")


def run(payload):
    print("relay2 survey", flush=True)
    yt_dlp_plain()
    with ThreadPoolExecutor(max_workers=14) as pool:
        jobs = [pool.submit(cobalt_probe, i) for i in COBALT]
        jobs += [pool.submit(invidious_probe, i) for i in INVIDIOUS]
        jobs += [pool.submit(piped_probe, i) for i in PIPED]
        for j in jobs:
            j.result()
    print("relay2 done", flush=True)
    return 0
