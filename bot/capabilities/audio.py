"""video/audio file or direct link -> a single audio file, sent back."""
import os
import re
import shutil
import subprocess
import urllib.request

from bot.telegram import Bot

HELP = [
    "ابعتلي فيديو وأنا هرجّعلك الصوت بس، جاهز تسمعه.",
    "",
    "• حوّل الفيديو من الجاليري وابعته هنا زي أي فيديو.",
    "• أو ابعت لينك مباشر لملف فيديو.",
    "",
    "بشتغل على أي طول فيديو، بس كل ما يبقى أطول التحويل ياخد وقت أطول.",
]

MSG_FAIL = "حصلت مشكلة وأنا بحوّل الفيديو ده. جرّب تبعته تاني، ولو كررت نفس المشكلة قولي."
MSG_LINK_FAIL = ("مش قادر أحمّل من اللينك ده. المواقع زي يوتيوب بتمنع السيرفرات من التحميل. "
                 "حمّل الفيديو على تليفونك وابعته هنا كملف، وأنا هحوّله على طول.")
MSG_NO_AUDIO = "الفيديو ده مفيهوش صوت أصلاً، فمفيش حاجة أحوّلها."
MSG_BIG = "الفيديو ده أكبر من اللي أقدر أستلمه. جرّب تبعت نسخة أصغر."
MAX_BYTES = 2000 * 1024 * 1024


def _media(msg):
    for key in ("video", "video_note", "animation", "audio", "document"):
        f = msg.get(key)
        if not f or not f.get("file_id"):
            continue
        if key == "document" and f.get("mime_type") and not f["mime_type"].startswith(("video/", "audio/")):
            continue
        return f
    return None


def match(msg):
    """Decide whether this message is for us, and what the job looks like."""
    f = _media(msg)
    if f:
        if (f.get("file_size") or 0) > MAX_BYTES:
            return {"reply": "الفيديو ده أكبر من ٢ جيجا، وده أكبر حجم تليجرام بيسمح بيه. لو تقدر تجيبه بجودة أقل أو مقسّم جزئين، هرجّعلك صوت كل جزء."}
        return {
            "job": {
                "kind": "file",
                "file_id": f["file_id"],
                "file_size": f.get("file_size") or 0,
                "file_name": f.get("file_name") or msg.get("caption") or "",
                "duration": f.get("duration") or 0,
            }
        }
    text = (msg.get("text") or "").strip()
    if text and not text.startswith("/"):
        for word in text.split():
            if word.startswith(("http://", "https://")):
                return {"job": {"kind": "url", "url": word}}
    return None


def ack():
    return "استلمت الفيديو، بحوّله دلوقتي. هستغرق شوية على حسب طوله."


def run(payload):
    bot = Bot.from_env()
    # Telethon reads a string chat id as a phone number; it must be an integer.
    chat_id = int(payload["chat_id"])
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
            src = bot.download_file(
                payload.get("file_id") or "",
                workdir,
                chat_id=chat_id,
                message_id=payload.get("message_id"),
            )
        print("downloaded:", os.path.getsize(src) if src else 0, "bytes", flush=True)
        info = _info(src)
        if not info["media"]:
            print("not a media file (a link that returned a web page?)", flush=True)
            bot.send_text(chat_id, MSG_LINK_FAIL if payload.get("kind") == "url" else MSG_FAIL, reply_to)
            print("replied: link failure notice sent", flush=True)
            return 1
        if not info["audio"]:
            bot.send_text(chat_id, MSG_NO_AUDIO, reply_to)
            return 0
        out = os.path.join(workdir, "out." + _audio_ext())
        duration = _to_audio(src, out, info["duration"])
        print("audio:", os.path.getsize(out), "bytes,", int(duration), "s", flush=True)
        bot.send_audio(chat_id, out, title, duration, reply_to)
        print("sent", flush=True)
        return 0
    except Exception as e:
        msg = repr(e)
        for secret in (payload.get("url"), payload.get("file_id")):
            if secret:
                msg = msg.replace(str(secret), "<hidden>")
        print("ERROR:", msg, flush=True)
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
        # do not echo yt-dlp stderr: it can contain the link the owner sent
        print("yt-dlp could not handle the link (exit", r.returncode, "), trying a direct download", flush=True)
    dest = os.path.join(workdir, "input.bin")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
        shutil.copyfileobj(r, f)
    return dest


def _info(path):
    """What ffmpeg itself says about the file. No ffprobe: only ffmpeg is guaranteed."""
    out = subprocess.run(["ffmpeg", "-hide_banner", "-i", path], capture_output=True, text=True)
    err = out.stderr
    duration = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    return {"media": "Input #0" in err, "audio": "Audio:" in err, "duration": duration}


def _has_encoder(name):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return name in out.stdout


def _audio_ext(has_cover=False):
    """Opus in Ogg when the build has it, otherwise AAC in M4A.

    A cover forces M4A: ffmpeg cannot write a picture into an Ogg file.
    """
    if has_cover:
        return "m4a"
    return "ogg" if _has_encoder("libopus") else "m4a"


def _to_audio(src, dst, duration, title=None, cover=None):
    """Speech-friendly mono audio, sized to stay under Telegram's 50 MB upload.

    A cover image decides the container: an m4a carries a title and an embedded
    picture, an ogg carries the title but ffmpeg cannot write a cover into ogg
    at all, so asking for a cover means paying the m4a size.
    """
    bitrate = "24k" if duration <= 3 * 3600 else ("16k" if duration <= 5 * 3600 else "12k")
    if cover and not dst.endswith(".m4a"):
        raise ValueError("a cover needs an m4a path")
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src]
    if cover:
        # No -vn here: it would also drop the cover image. The audio map below
        # already keeps the video stream out.
        args += ["-i", cover, "-ac", "1"]
    else:
        args += ["-vn", "-ac", "1"]
    if dst.endswith(".ogg"):
        args += ["-c:a", "libopus", "-b:a", bitrate, "-vbr", "off", "-application", "voip"]
    elif cover:
        args += ["-map", "0:a", "-map", "1:v", "-c:a", "aac", "-b:a", "48k",
                 "-c:v", "mjpeg", "-disposition:v", "attached_pic",
                 "-metadata:s:v", "title=Album cover", "-metadata:s:v", "comment=Cover (front)"]
    else:
        args += ["-c:a", "aac", "-b:a", "48k"]
    if title:
        args += ["-metadata", f"title={title}", "-metadata", f"artist={title}"]
    subprocess.run(args + [dst], check=True)
    return duration