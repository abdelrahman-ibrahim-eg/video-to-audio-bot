"""A lecture video in -> the audio, then the transcript as a PDF.

Two things come back from one message, in the order they are ready: the audio
first, because it is quick, then the transcript, which takes minutes on a long
recording. The transcript is also written to out/transcript.json, which is what
the summary and the spoken version will read, so the lecture is only ever
transcribed once.
"""
import os
import shutil
import urllib.error

from bot.arabic_pdf import stamp
from bot.capabilities import transcribe
from bot.capabilities.audio import MSG_BIG, MSG_FAIL, MSG_LINK_FAIL, MSG_NO_AUDIO, _info, _to_audio
from bot.telegram import Bot

HELP = [
    "ابعتلي فيديو المحاضرة وأنا هرجّعلك حاجتين: الصوت لوحده تسمعه، وتفريغ المحاضرة في ملف PDF.",
    "",
    "• حوّل الفيديو من الجاليري وابعته هنا زي أي فيديو.",
    "• التفريغ بياخد وقت على حسب طول المحاضرة، والصوت بييجي الأول.",
]

ACK = "استلمت المحاضرة. هبعتلك الصوت الأول، وبعدين ملف التفريغ لما يخلص."
MSG_ASR_FAIL = ("الصوت اتبعتلك تمام، بس التفريغ وقع في النص. جرّب تبعت المحاضرة تاني، "
                "ولو حصل نفس الحاجة قوللي.")
MSG_ASR_QUOTA = ("الصوت اتبعتلك. التفريغ مش هيشتغل دلوقتي لأن حصة المجاني بتاعت النهاردة خلصت، "
                 "وبترجع بكرة. ابعتلي المحاضرة بكرة وأنا هفرّغها.")


def match(msg):
    for key in ("video", "video_note", "animation", "audio", "document"):
        f = msg.get(key)
        if not f or not f.get("file_id"):
            continue
        if key == "document" and f.get("mime_type") and not f["mime_type"].startswith(("video/", "audio/")):
            continue
        if (f.get("file_size") or 0) > 2000 * 1024 * 1024:
            return {"reply": "الملف ده أكبر من ٢ جيجا، وده أكبر حجم تليجرام بيسمح بيه."}
        return {"job": {"kind": "file", "file_id": f["file_id"],
                        "file_size": f.get("file_size") or 0,
                        "file_name": f.get("file_name") or msg.get("caption") or "",
                        "duration": f.get("duration") or 0}}
    return None


def ack():
    return ACK


def run(payload):
    bot = Bot.from_env()
    chat_id = int(payload["chat_id"])
    reply_to = payload.get("message_id")
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "lecture")
    os.makedirs(work, exist_ok=True)
    title = (payload.get("file_name") or "المحاضرة").rsplit(".", 1)[0][:60]
    try:
        if not bot.mtproto and payload.get("file_size", 0) > 20 * 1024 * 1024:
            bot.send_text(chat_id, MSG_BIG, reply_to)
            return 0
        src = bot.download_file(payload.get("file_id") or "", work,
                                chat_id=chat_id, message_id=payload.get("message_id"))
        print("downloaded", os.path.getsize(src) if src else 0, "bytes", flush=True)
        info = _info(src)
        if not info["media"]:
            bot.send_text(chat_id, MSG_LINK_FAIL, reply_to)
            return 1
        if not info["audio"]:
            bot.send_text(chat_id, MSG_NO_AUDIO, reply_to)
            return 0

        out = os.path.join(work, "out.ogg")
        duration = _to_audio(src, out, info["duration"])
        bot.send_audio(chat_id, out, title, duration, reply_to)
        print("audio sent", os.path.getsize(out), "bytes", int(duration), "s", flush=True)

        try:
            data = transcribe.lecture(src, work, os.environ.get("CF_API_TOKEN", ""),
                                      os.environ.get("CF_ACCOUNT_ID", ""))
        except urllib.error.HTTPError as e:
            body = e.read()[:300].decode("utf-8", "replace")
            print("transcription failed:", e.code, body, flush=True)
            quota = e.code in (429, 402) or "quota" in body.lower() or "capacity" in body.lower()
            bot.send_text(chat_id, MSG_ASR_QUOTA if quota else MSG_ASR_FAIL, reply_to)
            return 1
        except Exception as e:
            print("transcription failed:", type(e).__name__, str(e)[:200], flush=True)
            bot.send_text(chat_id, MSG_ASR_FAIL, reply_to)
            return 1

        paths = transcribe.write_outputs(data, os.path.join(work, "out"), work)
        caption = f"تفريغ المحاضرة — {stamp(data['duration'])} — {len(data['segments'])} مقطع"
        bot.send_document(chat_id, paths["pdf"], caption, reply_to)
        print("transcript sent", flush=True)
        return 0
    except Exception as e:
        msg = repr(e)
        for secret in (payload.get("file_id"),):
            if secret:
                msg = msg.replace(str(secret), "<hidden>")
        print("ERROR:", msg, flush=True)
        bot.send_text(chat_id, MSG_FAIL, reply_to)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
