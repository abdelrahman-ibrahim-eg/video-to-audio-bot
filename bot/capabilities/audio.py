"""video/audio file or direct link -> a single audio file, sent back."""
import os
import shutil
import subprocess
import urllib.request

from bot.telegram import Bot

HELP = []
MSG_FAIL = "حصلت مشكلة وأنا بحوّل الفيديو ده. جرّب تبعته تاني، ولو كررت نفس المشكلة قولي."
MSG_NO_AUDIO = "الفيديو ده مفيهوش صوت أصلاً، فمفيش حاجة أحوّلها."
MSG_BIG = "الفيديو ده أكبر من اللي أقدر أستلمه. جرّب تبعت نسخة أصغر."


def run(payload):
    bot = Bot.from_env()
    chat_id = payload["chat_id"]
    reply_to = payload.get("message_id")
    title = (payload.get("file_name") or "تسجيل صوتي").rsplit(".", 1)[0][:60]
    workdir = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "job")
    os.makedirs(workdir, exist_ok=True)
    try:
        if payload.get("kind") == "url":
            src = _download_url(payload["url"], workdir)
        else:
            if not bot.mtproto and payload.get("file_size", 0) > 20 * 1024 * 1024:
                bot.send_text(chat_id, MSG_BIG, reply_to)
                return 0
            src = bot.download_file(payload["file_id"], workdir)
        print("downloaded:", src, os.path.getsize(src) if src else 0, "bytes", flush=True)
        if not _has_audio(src):
            bot.send_text(chat_id, MSG_NO_AUDIO, reply_to)
            return 0
        out = os.path.join(workdir, "out.ogg")
        duration = _to_audio(src, out)
        print("audio:", os.path.getsize(out), "bytes,", int(duration), "s", flush=True)
        bot.send_audio(chat_id, out, title, duration, reply_to)
        print("sent", flush=True)
        return 0
    except Exception as e:
        print("ERROR:", repr(e), flush=True)
        bot.send_text(chat_id, MSG_FAIL, reply_to)
        return 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def _download_url(url, workdir):
    target = os.path.join(workdir, "input.%(ext)s")
    if shutil.which("yt-dlp"):
        r = subprocess.run(
            ["yt-dlp", "--no-playlist", "-f", "bv*+ba/b", "--merge-output-format", "mp4", "-o", target, url],
            capture_output=True,
            text=True,
            timeout=1800,
        )
        if r.returncode == 0:
            for name in os.listdir(workdir):
                if name.startswith("input."):
                    return os.path.join(workdir, name)
        print("yt-dlp failed:", r.stderr[-800:], flush=True)
    dest = os.path.join(workdir, "input.bin")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    return dest


def _probe(args):
    out = subprocess.run(["ffprobe", "-v", "error", *args], capture_output=True, text=True)
    return out.stdout.strip()


def _duration(path):
    try:
        return float(_probe(["-show_entries", "format=duration", "-of", "default=nw=1:nk=1", path]))
    except ValueError:
        return 0.0


def _has_audio(path):
    return bool(_probe(["-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path]))


def _to_audio(src, dst):
    """Speech-friendly mono Opus, sized to stay under Telegram's 50 MB upload."""
    duration = _duration(src)
    bitrate = "24k" if duration <= 3 * 3600 else ("16k" if duration <= 5 * 3600 else "12k")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-vn",
         "-ac", "1", "-c:a", "libopus", "-b:a", bitrate, "-vbr", "off", "-application", "voip", dst],
        check=True,
    )
    return duration
