"""Can a third party fetch the video for us?

Our runner's IP is blocked by YouTube. This survey asks whether a free,
no-key service will hand back real media bytes for a YouTube link, from this
same runner, right now. It only measures: it prints one line per attempt and
sends nothing to the owner.

Never prints the owner's link or id.
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

YT = "https://www.youtube.com/watch?v=BaW_jenozKc"
YT_ID = "BaW_jenozKc"
TT = "https://www.tiktok.com/@scout2015/video/6718335390845095173"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36"


def _req(url, data=None, headers=None, timeout=25, method=None):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read(400_000)
        return r.status, dict(r.headers), body


def _json(url, data=None, headers=None, timeout=25):
    s, h, b = _req(url, data=data, headers=headers, timeout=timeout)
    return s, h, json.loads(b.decode("utf-8", "replace"))


def _say(tag, text):
    print(f"{tag}: {text}"[:400], flush=True)


# ---------------------------------------------------------------- yt-dlp clients
def yt_dlp_clients():
    """Same blocked IP, different player client. Cheap to test, so test it."""
    for client in ("android", "ios", "tv", "web_safari", "mweb"):
        t = time.time()
        try:
            r = subprocess.run(
                ["yt-dlp", "--simulate", "--no-warnings", "--socket-timeout", "20",
                 "--extractor-args", f"youtube:player_client={client}",
                 "-O", "%(format_id)s|%(acodec)s", YT],
                capture_output=True, text=True, timeout=120)
            last = (r.stderr.strip().splitlines() or [""])[-1][:160]
            _say(f"yt-dlp[{client}]", f"exit={r.returncode} {int(time.time()-t)}s :: "
                 + (r.stdout.strip().splitlines() or [""])[0][:80] if r.returncode == 0 else
                 f"yt-dlp[{client}]: exit={r.returncode} {int(time.time()-t)}s :: {last}")
        except Exception as e:
            _say(f"yt-dlp[{client}]", f"harness error {e!r}")


# ---------------------------------------------------------------- cobalt
def cobalt_instances():
    try:
        s, h, data = _json("https://instances.cobalt.best/instances.json", timeout=20)
    except Exception as e:
        _say("cobalt[list]", f"could not load instance list: {e!r}")
        return []
    out = []
    for item in data if isinstance(data, list) else []:
        api = item.get("api") or ""
        services = [x.get("service") for x in item.get("services", []) if isinstance(x, dict)]
        if not api or item.get("turnstile") or item.get("key_required"):
            continue
        if "youtube" not in services:
            continue
        out.append(api.rstrip("/"))
    _say("cobalt[list]", f"{len(out)} instances without turnstile/key, first: {out[:6]}")
    return out[:6]


def cobalt_probe(api):
    body = json.dumps({"url": YT, "downloadMode": "audio", "audioFormat": "mp3"}).encode()
    t = time.time()
    try:
        s, h, j = _json(api + "/", data=body,
                        headers={"Content-Type": "application/json", "Accept": "application/json"},
                        timeout=30)
        status = j.get("status")
        if status in ("tunnel", "redirect"):
            link = j.get("url") or ""
            try:
                s2, h2, b = _req(link, headers={"Range": "bytes=0-200000"}, timeout=40)
                _say(f"cobalt[{api}]", f"status={status} media HTTP {s2} {h2.get('Content-Type')} "
                     f"{len(b)}B in {int(time.time()-t)}s :: WORKS")
            except Exception as e:
                _say(f"cobalt[{api}]", f"status={status} but media fetch failed {e!r}")
        elif status == "picker":
            _say(f"cobalt[{api}]", f"status=picker (needs interaction) in {int(time.time()-t)}s")
        else:
            _say(f"cobalt[{api}]", f"HTTP {s} status={status} error={json.dumps(j.get('error'))[:160]} "
                 f"in {int(time.time()-t)}s")
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read(400).decode("utf-8", "replace")
        except Exception:
            pass
        _say(f"cobalt[{api}]", f"HTTPError {e.code} {e.headers.get('Retry-After') or ''} "
             f"in {int(time.time()-t)}s :: {detail[:160]}")
    except Exception as e:
        _say(f"cobalt[{api}]", f"failed in {int(time.time()-t)}s {e!r}")


# ---------------------------------------------------------------- invidious
def invidious_instances():
    try:
        s, h, data = _json("https://api.invidious.io/instances.json?pretty=0&sort_by=type,users", timeout=20)
    except Exception as e:
        _say("invidious[list]", f"could not load list: {e!r}")
        return []
    out = []
    for name, info in data if isinstance(data, list) else []:
        try:
            if info.get("type") != "https" or not info.get("api"):
                continue
            uri = (info.get("uri") or "").rstrip("/")
            if uri:
                out.append(uri)
        except Exception:
            continue
    _say("invidious[list]", f"{len(out)} api instances, first: {out[:6]}")
    return out[:6]


def invidious_probe(base):
    t = time.time()
    try:
        s, h, j = _json(f"{base}/api/v1/videos/{YT_ID}?fields=title,adaptiveFormats,formatStreams", timeout=25)
        fmts = (j.get("adaptiveFormats") or []) + (j.get("formatStreams") or [])
        audio = [f for f in fmts if str(f.get("type", "")).startswith("audio")]
        if not audio:
            _say(f"invidious[{base}]", f"HTTP {s} but no audio formats in {int(time.time()-t)}s")
            return
        url = audio[0].get("url") or ""
        if not url:
            _say(f"invidious[{base}]", f"HTTP {s} audio format without url (needs signature) {int(time.time()-t)}s")
            return
        s2, h2, b = _req(url, headers={"Range": "bytes=0-200000"}, timeout=40)
        _say(f"invidious[{base}]", f"media HTTP {s2} {h2.get('Content-Type')} {len(b)}B "
             f"in {int(time.time()-t)}s :: WORKS")
    except urllib.error.HTTPError as e:
        _say(f"invidious[{base}]", f"HTTPError {e.code} in {int(time.time()-t)}s")
    except Exception as e:
        _say(f"invidious[{base}]", f"failed in {int(time.time()-t)}s {e!r}")


# ---------------------------------------------------------------- piped
def piped_instances():
    try:
        s, h, data = _json("https://piped-instances.kavin.rocks/", timeout=20)
    except Exception as e:
        _say("piped[list]", f"could not load list: {e!r}")
        return []
    out = [i.get("api_url", "").rstrip("/") for i in (data or []) if i.get("api_url")]
    _say("piped[list]", f"{len(out)} instances, first: {out[:6]}")
    return out[:6]


def piped_probe(base):
    t = time.time()
    try:
        s, h, j = _json(f"{base}/streams/{YT_ID}", timeout=25)
        audio = j.get("audioStreams") or []
        if not audio:
            _say(f"piped[{base}]", f"HTTP {s} but no audioStreams in {int(time.time()-t)}s")
            return
        url = audio[0].get("url") or ""
        s2, h2, b = _req(url, headers={"Range": "bytes=0-200000"}, timeout=40)
        _say(f"piped[{base}]", f"media HTTP {s2} {h2.get('Content-Type')} {len(b)}B "
             f"in {int(time.time()-t)}s :: WORKS")
    except urllib.error.HTTPError as e:
        _say(f"piped[{base}]", f"HTTPError {e.code} in {int(time.time()-t)}s")
    except Exception as e:
        _say(f"piped[{base}]", f"failed in {int(time.time()-t)}s {e!r}")


# ---------------------------------------------------------------- tikwm (tiktok)
def tikwm():
    t = time.time()
    try:
        s, h, j = _json("https://tikwm.com/api/?url=" + urllib.parse.quote(TT, safe=""), timeout=30)
        d = j.get("data") or {}
        _say("tikwm[tiktok]", f"HTTP {s} code={j.get('code')} has_play={bool(d.get('play'))} "
             f"has_music={bool(d.get('music'))} in {int(time.time()-t)}s")
    except Exception as e:
        _say("tikwm[tiktok]", f"failed in {int(time.time()-t)}s {e!r}")


def run(payload):
    print("relay survey", flush=True)
    yt_dlp_clients()
    with ThreadPoolExecutor(max_workers=10) as pool:
        jobs = [pool.submit(cobalt_probe, i) for i in cobalt_instances()]
        jobs += [pool.submit(invidious_probe, i) for i in invidious_instances()]
        jobs += [pool.submit(piped_probe, i) for i in piped_instances()]
        jobs.append(pool.submit(tikwm))
        for j in jobs:
            j.result()
    print("relay survey done", flush=True)
    return 0
