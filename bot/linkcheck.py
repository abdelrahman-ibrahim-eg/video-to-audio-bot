"""Which platforms can this runner actually fetch? Evidence, not guesses.

Dispatched once by hand; it prints one line per platform and never sends
anything to the owner.
"""
import subprocess

URLS = [
    ("YouTube", "https://www.youtube.com/watch?v=BaW_jenozKc"),
    ("Facebook", "https://www.facebook.com/watch/?v=10153231379946729"),
    ("Instagram", "https://www.instagram.com/p/aye83DjauH/"),
    ("TikTok", "https://www.tiktok.com/@scout2015/video/6718335390845095173"),
    ("X/Twitter", "https://twitter.com/starwars/status/665052190608723968"),
    ("Vimeo", "https://vimeo.com/76979871"),
    ("Dailymotion", "https://www.dailymotion.com/video/x2hwqn9"),
    ("direct mp4", "https://www.w3schools.com/html/mov_bbb.mp4"),
    ("Telegram post", "https://t.me/telegram/1"),
]


def run(payload):
    print("yt-dlp", subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True).stdout.strip(), flush=True)
    for name, url in URLS:
        try:
            r = subprocess.run(
                ["yt-dlp", "--simulate", "--no-playlist", "--no-warnings", "--socket-timeout", "20",
                 "-O", "%(extractor)s|%(title).40s|%(duration)s", url],
                capture_output=True, text=True, timeout=120)
            out = (r.stdout.strip().splitlines() or [""])[0][:100]
            err = (r.stderr.strip().splitlines() or [""])[-1][:200]
            print(f"{name}: exit={r.returncode} :: {out if r.returncode == 0 else err}", flush=True)
        except Exception as e:
            print(f"{name}: harness error {e!r}", flush=True)
    return 0
