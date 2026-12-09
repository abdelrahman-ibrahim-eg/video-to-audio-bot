"""A lecture video in -> the audio, then the transcript as a PDF.

Two things come back from one message, in the order they are ready: the audio
first, because it is quick, then the transcript, which takes minutes on a long
recording. The transcript is also written to out/transcript.json, which is what
the summary and the spoken version will read, so the lecture is only ever
transcribed once.
"""
import json
import os
import shutil
import urllib.error
import urllib.request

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
NEURONS_PER_DAY = 10000
NEURONS_PER_MINUTE = 47  # measured: a 22-window lecture cost 4088 neurons
MSG_QUOTA_OK = ("فاضل من حصة التفريغ المجانية حوالي {pct}% على الأقل. "
                "المحاضرة دي محتاجة حوالي {need}%، فبدأت أفرّغ.")
MSG_QUOTA_SHORT = ("الصوت اتبعتلك. التفريغ محتاج حوالي {need}% من الحصة المجانية، وفاضل {pct}% بس، "
                   "فمش هينفع أفرّغها دلوقتي. الحصة بترجع بالتدريج بعد ٢٤ ساعة من الاستخدام، "
                   "فابعتلي المحاضرة بعد شوية وأنا هفرّغها.")
MSG_QUOTA_UNKNOWN = "مش قادر أتأكد من حصة التفريغ دلوقتي، فهبدأ أفرّغ على طول."
MSG_ASR_QUOTA = ("الصوت اتبعتلك. التفريغ مش هيشتغل دلوقتي لأن حصة المجاني بتاعت النهاردة خلصت، "
                 "وبترجع بكرة. ابعتلي المحاضرة بكرة وأنا هفرّغها.")


def _quota(cf, acc):
    """How much of the free allowance is probably left, counted conservatively.

    The allowance does not reset on the UTC day: Cloudflare counts the last day
    of usage, so yesterday's spend still blocks today's. Summing today and
    yesterday over-counts once yesterday has aged out, and over-counting is the
    right way to be wrong here: the bot says it cannot transcribe yet instead of
    promising room it does not have and dying halfway through a lecture.

    Returns None when the answer cannot be had at all.
    """
    if not cf or not acc:
        return None
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    first = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    last = now.strftime("%Y-%m-%d")
    query = ("query { viewer { accounts(filter: {accountTag: \"%s\"}) { "
             "aiInferenceAdaptiveGroups(limit: 200, filter: {date_geq: \"%s\", date_leq: \"%s\"}) { "
             "sum { totalNeurons } } } } }" % (acc, first, last))
    req = urllib.request.Request(
        "https://api.cloudflare.com/client/v4/graphql",
        data=json.dumps({"query": query}).encode(),
        headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
        groups = data["data"]["viewer"]["accounts"][0]["aiInferenceAdaptiveGroups"]
        used = sum((g.get("sum") or {}).get("totalNeurons") or 0 for g in groups)
        return max(0.0, NEURONS_PER_DAY - used)
    except Exception as e:
        print("quota lookup failed:", type(e).__name__, str(e)[:120], flush=True)
        return None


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

        cf, acc = os.environ.get("CF_API_TOKEN", ""), os.environ.get("CF_ACCOUNT_ID", "")
        need = max(1, int(info["duration"] / 60 * NEURONS_PER_MINUTE))
        remaining = _quota(cf, acc)
        if remaining is None:
            bot.send_text(chat_id, MSG_QUOTA_UNKNOWN, reply_to)
        else:
            pct, need_pct = int(100 * remaining / NEURONS_PER_DAY), int(100 * need / NEURONS_PER_DAY) + 1
            print("quota left", round(remaining, 1), "need", need, flush=True)
            if remaining < need * 1.05:
                bot.send_text(chat_id, MSG_QUOTA_SHORT.format(pct=pct, need=need_pct), reply_to)
                return 0
            bot.send_text(chat_id, MSG_QUOTA_OK.format(pct=pct, need=need_pct), reply_to)

        try:
            data = transcribe.lecture(src, work, cf, acc)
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
