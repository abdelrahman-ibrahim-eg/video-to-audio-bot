"""Name the audio and give it a cover, after the fact.

He gets the audio first and decides later that he wants it named and covered, so
the way in is a reply: he replies to that audio message with a picture and a
name. Nothing else in the chat can trigger it, because a picture that is not a
reply to an audio is just a picture.

The reply decides which audio, always. There is no "most recent audio" anywhere
in this file on purpose: a stray photo must never silently rename something.
"""
import os
import shutil
import subprocess

from bot.capabilities.audio import _to_audio
from bot.telegram import Bot

HELP = [
    "عايز تسمّي الصوت وتحطله صورة؟ اعمل reply على رسالة الصوت بصورة، واكتب الاسم في وصف الصورة.",
    "لو بعت الصورة من غير اسم، هستخدم اسم الصوت اللي عنده.",
]

ACK = "استلمت. هبعتلك نفس الصوت بالاسم والصورة."
MSG_FAIL = "مش قادر أعدّل الصوت ده. جرّب تعمل reply على رسالة الصوت نفسها بصورة تانية."
MSG_NO_AUDIO = "الصورة دي مش reply على رسالة صوت، فمفيش صوت أعدّله. اعمل reply على الصوت اللي عايز تسمّيه."
MAX_PHOTO = 20 * 1024 * 1024


def _photo(msg):
    sizes = msg.get("photo") or []
    if not sizes:
        return None
    best = max(sizes, key=lambda p: (p.get("width") or 0) * (p.get("height") or 0))
    return best


def match(msg):
    photo = _photo(msg)
    if not photo:
        return None
    replied = msg.get("reply_to_message") or {}
    audio = replied.get("audio")
    if not audio or not audio.get("file_id"):
        # A picture with no audio behind it is not our business.
        return {"reply": MSG_NO_AUDIO} if msg.get("reply_to_message") else None
    if (audio.get("file_size") or 0) > 2000 * 1024 * 1024:
        return {"reply": "الصوت ده كبير أكتر من اللي أقدر أستلمه."}
    name = (msg.get("caption") or "").strip()
    if not name:
        name = (audio.get("title") or "").strip() or "تسجيل صوتي"
    return {"job": {
        "kind": "cover",
        "photo_file_id": photo["file_id"],
        "audio_file_id": audio["file_id"],
        "audio_message_id": replied.get("message_id"),
        "audio_size": audio.get("file_size") or 0,
        "audio_duration": audio.get("duration") or 0,
        "name": name[:60],
    }}


def ack():
    return ACK


def _square_jpeg(src, dst, size):
    """Telegram's thumbnail wants a small square; the embedded cover can be bigger."""
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", src,
                    "-vf", f"scale={size}:{size}:force_original_aspect_ratio=increase,crop={size}:{size}",
                    "-q:v", "3", dst], check=True)
    return dst


def run(payload):
    bot = Bot.from_env()
    chat_id = int(payload["chat_id"])
    reply_to = payload.get("message_id")
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "cover")
    os.makedirs(work, exist_ok=True)
    try:
        audio = bot.download_file(payload["audio_file_id"], work, chat_id=chat_id,
                                  message_id=payload.get("audio_message_id"))
        print("audio downloaded", os.path.getsize(audio) if audio else 0, "bytes", flush=True)
        picture = bot.download_file(payload["photo_file_id"], work, chat_id=chat_id,
                                    message_id=reply_to)
        print("picture downloaded", os.path.getsize(picture) if picture else 0, "bytes", flush=True)

        cover_big = _square_jpeg(picture, os.path.join(work, "cover.jpg"), 600)
        thumb = _square_jpeg(picture, os.path.join(work, "thumb.jpg"), 320)
        name = payload.get("name") or "تسجيل صوتي"
        out = os.path.join(work, "named.m4a")
        duration = _to_audio(audio, out, payload.get("audio_duration") or 0, title=name, cover=cover_big)
        print("named audio", os.path.getsize(out), "bytes", flush=True)

        bot.send_audio(chat_id, out, name, duration, reply_to, thumbnail=thumb)
        print("cover audio sent", flush=True)
        return 0
    except Exception as e:
        msg = repr(e)
        for secret in (payload.get("audio_file_id"), payload.get("photo_file_id")):
            if secret:
                msg = msg.replace(str(secret), "<hidden>")
        print("ERROR:", msg, flush=True)
        bot.send_text(chat_id, MSG_FAIL, reply_to)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
