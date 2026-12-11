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
from datetime import datetime, timedelta, timezone

from bot import allowance
from bot.arabic_pdf import build_pdf, stamp
from bot.capabilities import summarize, transcribe, voice
from bot.capabilities.audio import MSG_BIG, MSG_FAIL, MSG_LINK_FAIL, MSG_NO_AUDIO, _info, _to_audio
from bot.telegram import Bot

HELP = [
    "ابعتلي فيديو المحاضرة، وأنا هرجّعلك:",
    "• الصوت لوحده تسمعه،",
    "• تفريغ المحاضرة كامل في ملف PDF،",
    "• ملخص مكتوب تقراه في دقيقة،",
    "• نفس الملخص بصوت تسمعه وإنت ماشي،",
    "• وصورة واسم على الصوت لو عايز: اعمل reply على رسالة الصوت بصورة.",
    "",
    "• حوّل الفيديو من الجاليري وابعته هنا زي أي فيديو.",
    "• التفريغ بياخد وقت على حسب طول المحاضرة، والصوت بييجي الأول.",
]

ACK = "استلمت المحاضرة. هبعتلك الصوت الأول، وبعده التفريغ والملخص مكتوب وبصوت."
MSG_ASR_FAIL = ("الصوت اتبعتلك تمام، بس التفريغ وقع في النص. جرّب تبعت المحاضرة تاني، "
                "ولو حصل نفس الحاجة قوللي.")
NEURONS_PER_DAY = 10000
NEURONS_PER_MINUTE = 47  # measured: a 22-window lecture cost 4088 neurons
# The summary that follows the transcript is part of this job, so the gate has to
# count it too, or the run dies between the transcript and the summary. It is a
# budget, not a guess about the price: what the summary really spent is measured
# and written to the same log, so tomorrow's gate is exact.
SUMMARY_BUDGET = 1200
MSG_QUOTA_OK = ("فاضل من حصة التفريغ المجانية حوالي {pct}% على الأقل. "
                "المحاضرة دي محتاجة حوالي {need}%، فبدأت أفرّغ.")
# Refused before it starts: the lecture would run out of allowance partway, so
# what he gets is the audio and a time he can send it again.
MSG_QUOTA_SHORT = ("الصوت اتبعتلك. المحاضرة دي محتاجة حوالي {need}% من حصة التفريغ المجانية، "
                   "{left}، فمش هينفع أفرّغها دلوقتي وأنا عارف إنها هتقطع في النص. {when}"
                   "ابعتلي المحاضرة تاني بعد كده وأنا هفرّغها كاملة.")
MSG_QUOTA_UNKNOWN = "مش قادر أتأكد من حصة التفريغ دلوقتي، فهبدأ أفرّغ على طول."
MSG_QUOTA_ROOM = "الحصة المجانية فيها مكان للمحاضرة دي دلوقتي، فبدأت أفرّغ."
MSG_QUOTA_SPENT = ("الصوت اتبعتلك. الحصة المجانية للتفريغ مستهلكة دلوقتي. {when}"
                   "ابعتلي المحاضرة بعد كده وأنا هفرّغها.")
MSG_WHEN = "أقرب وقت فيه مكان لمحاضرة زي دي {clock}."
# Two walls, and the message below has to be true about both: the job is killed
# at sixty minutes, and a day's allowance only covers about three hours. Past
# either one the lecture can never finish, so it is refused up front.
LECTURE_MAX_MIN = 180
MSG_TOO_LONG = ("الصوت اتبعتلك. المحاضرة دي أطول من اللي أقدر أفرّغه في مرة واحدة، "
                "وأقصى حاجة بتفرّغها حوالي ٣ ساعات. قسّمها جزئين وابعتلي كل جزء لوحده.")
# Three ways a run can stop halfway, each said plainly: what arrived, where it
# stopped, and what he can do next. Never a promise that something will resume
# by itself, because nothing does.
MSG_PARTIAL_QUOTA = ("الحصة المجانية للتفريغ خلصت وأنا في نص المحاضرة، فبعتلك الجزء اللي خلص لحد {upto}. "
                     "{when}ابعتلي المحاضرة تاني بعد كده وأنا هفرّغها من الأول.")
MSG_PARTIAL_TIME = ("الجلسة وصلت لآخر وقت مسموح لي وأنا في نص المحاضرة، فبعتلك الجزء اللي خلص لحد {upto} "
                    "من {total}. ابعتلي الباقي في رسالة لوحده وأنا هفرّغه.")
MSG_PARTIAL_ERROR = ("حصلت مشكلة وأنا بفرّغ، فبعتلك الجزء اللي خلص لحد {upto} من {total}. "
                     "جرّب تبعت المحاضرة تاني وأنا هكمّل.")
MSG_ASR_QUOTA = ("الصوت اتبعتلك. حصة التفريغ المجانية خلصت قبل ما أبدأ أفرّغ. {when}"
                 "ابعتلي المحاضرة بعد كده وأنا هفرّغها.")
MSG_TIME_NONE = ("الصوت اتبعتلك. الوقت المسموح للجلسة خلص قبل ما أبدأ أفرّغ لأن المحاضرة طويلة. "
                 "قسّمها جزئين وابعتلي كل جزء لوحده.")
MSG_NO_SUMMARY = ("التفريغ اتبعتلك، بس الملخص وقع في النص. جرّب تبعت المحاضرة تاني، "
                  "ولو كررت نفس الحاجة قوللي.")
MSG_NO_SPOKEN = "النسخة الصوتية من الملخص مش متاحة دلوقتي، والملخص مكتوب فوق."
MSG_SUMMARY_PARTIAL = "الملخص ده للجزء اللي اترفع بس."
SUMMARY_TITLE = "ملخص المحاضرة"
MSG_PAUSED = ("استلمت المحاضرة والصوت اهو معاك. التفريغ واقف شوية دلوقتي عشان بصلّح حاجة "
              "في البوت، وهبعتلك أول ما يرجع.")
# The workflow log is public and the transcriber used to write fragments of his
# speech into it. While that is being closed, a real lecture must not start.
# Flip to False only when the fix is on main.
LECTURES_PAUSED = False


def _estimate(cf, acc):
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


def _capacity(cf, acc, work):
    """Ask Cloudflare itself, with one second of silence.

    The usage dashboard buckets by UTC day, so it can read zero while the real
    counter still holds yesterday's spend. Trusting it once started a lecture
    that died at window ten of twenty-two. A one-second ping costs about one
    neuron and answers the only question that matters: will another call be
    accepted right now. True means yes, False means the allowance is spent,
    None means the answer could not be had.
    """
    import subprocess
    from bot.capabilities import transcribe as tr
    clip = os.path.join(work, "ping.mp3")
    try:
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "anullsrc=r=16000:cl=mono", "-t", "1", "-b:a", "32k", clip], check=True)
        tr._transcribe(clip, cf, acc)
        return True
    except urllib.error.HTTPError as e:
        body = e.read()[:300].decode("utf-8", "replace")
        print("capacity ping:", e.code, body[:120], flush=True)
        if e.code in (429, 402) or "allocation" in body.lower():
            return False
        return None
    except Exception as e:
        print("capacity ping failed:", type(e).__name__, str(e)[:120], flush=True)
        return None


def match(msg):
    for key in ("video", "video_note", "animation", "audio", "voice", "document"):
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


def _deliver_summary(bot, chat_id, reply_to, data, cf, acc, work, mode="all"):
    """The written summary, then the same summary spoken.

    Each half is tried on its own, so neither can take the transcript down with
    it: a failure is one plain line, never a dead run and never a promise of
    something that did not arrive.
    """
    try:
        result = summarize.summarize(data, cf, acc)
    except Exception as e:
        print("summary failed:", type(e).__name__, str(e)[:200], flush=True)
        bot.send_text(chat_id, MSG_NO_SUMMARY if mode == "all" else "مقدرتش أعمل الملخص دلوقتي. جرّب الزر تاني.", reply_to)
        return
    text = (result.get("text") or "").strip()
    if result.get("neurons"):
        allowance.record(result["neurons"], note="summary")
        print("summary cost", result["neurons"], "neurons", flush=True)
    if not text:
        bot.send_text(chat_id, MSG_NO_SUMMARY if mode == "all" else "مقدرتش أعمل الملخص دلوقتي. جرّب الزر تاني.", reply_to)
        return
    note = "الملخص ده للجزء اللي خلص بس." if data.get("partial") or result.get("partial") else ""
    if mode != "spoken" and len(text) <= 3500:
        bot.send_text(chat_id, (note + "\n\n" + text) if note else text, reply_to)
        print("summary sent as a message", len(text), "chars", flush=True)
    elif mode != "spoken":
        path = os.path.join(work, "summary.pdf")
        paragraphs = [{"start": 0, "text": line} for line in text.split("\n") if line.strip()]
        build_pdf(paragraphs, path, work, SUMMARY_TITLE, note or None, every=10 ** 6)
        bot.send_document(chat_id, path, SUMMARY_TITLE, reply_to)
        print("summary sent as a pdf", len(text), "chars", flush=True)
    if mode == "summary":
        return
    try:
        spoken, seconds = voice.speak((note + " " + text) if mode == "spoken" and note else text, work)
        bot.send_audio(chat_id, spoken, SUMMARY_TITLE, seconds, reply_to)
    except Exception as e:
        print("spoken version failed:", type(e).__name__, str(e)[:160], flush=True)
        bot.send_text(chat_id, MSG_NO_SPOKEN if mode == "all" else "مقدرتش أطلع الملخص بصوت. جرّب الزر تاني أو اختار تلخيص مكتوب.", reply_to)


def run(payload):
    mode = payload.get("mode", "all")
    if mode not in ("all", "pdf", "summary", "spoken", "audio"):
        return 2
    legacy = mode == "all"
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

        if legacy or mode == "audio":
            out = os.path.join(work, "out.ogg")
            duration = _to_audio(src, out, info["duration"])
            bot.send_audio(chat_id, out, title, duration, reply_to)
            print("audio sent", os.path.getsize(out), "bytes", int(duration), "s", flush=True)
        if mode == "audio":
            return 0

        def tell(text):
            if not legacy:
                text = text.removeprefix("الصوت اتبعتلك. ").removeprefix("الصوت اتبعتلك تمام، بس ")
            bot.send_text(chat_id, text, reply_to)

        if LECTURES_PAUSED:
            bot.send_text(chat_id, MSG_PAUSED if legacy else "التفريغ والتلخيص واقفين شوية دلوقتي.", reply_to)
            print("paused: the transcript path is closed while the log leak is fixed", flush=True)
            return 0

        cf, acc = os.environ.get("CF_API_TOKEN", ""), os.environ.get("CF_ACCOUNT_ID", "")
        need = max(1, int(info["duration"] / 60 * NEURONS_PER_MINUTE)) + (0 if mode == "pdf" else SUMMARY_BUDGET)
        print("lecture needs", need, "neurons", flush=True)

        # A lecture longer than a whole day's allowance can never finish, and
        # refusing it forever would leave him with no way forward at all.
        if need > NEURONS_PER_DAY or info["duration"] > LECTURE_MAX_MIN * 60:
            tell(MSG_TOO_LONG)
            print("refused: longer than one session can transcribe", flush=True)
            return 0

        # The gate answers two questions now, not one. The log of what past runs
        # actually spent says whether this lecture will finish; the one-second
        # ping below is the backstop for spend the log cannot see. The dashboard
        # is only read when nothing has been measured yet.
        entries = allowance.load()
        fits, room = allowance.fits(entries, need)
        left = allowance.left_now(entries, _estimate(cf, acc))
        print("allowance left", None if left is None else round(left, 1),
              "fits", fits, "room", room, flush=True)
        if not fits:
            pct = int(100 * (left or 0) / NEURONS_PER_DAY)
            left_text = f"وفاضل {pct}% بس" if pct > 0 else "ومفيش منها فاضي دلوقتي"
            when = (MSG_WHEN.format(clock=allowance.clock_ar(room)) + " ") if room else ""
            tell(MSG_QUOTA_SHORT.format(
                need=int(100 * need / NEURONS_PER_DAY) + 1, left=left_text, when=when))
            print("refused before starting: it would not have finished", flush=True)
            return 0

        capacity = _capacity(cf, acc, work)
        if capacity is False:
            # The log said there was room, the ping says there is none: spend the
            # log cannot see. Say when the room comes back if the log can tell.
            room = allowance.room_at(entries, need)
            when = ""
            if room and room > datetime.now(timezone.utc) + timedelta(minutes=5):
                when = MSG_WHEN.format(clock=allowance.clock_ar(room)) + " "
            tell(MSG_QUOTA_SPENT.format(when=when))
            return 0
        if capacity is None:
            bot.send_text(chat_id, MSG_QUOTA_UNKNOWN, reply_to)
        elif left is None:
            bot.send_text(chat_id, MSG_QUOTA_ROOM, reply_to)
        else:
            pct = int(100 * left / NEURONS_PER_DAY)
            bot.send_text(chat_id, MSG_QUOTA_OK.format(
                pct=pct, need=int(100 * need / NEURONS_PER_DAY) + 1), reply_to)

        try:
            data = transcribe.lecture(src, work, cf, acc)
        except Exception as e:
            print("transcription failed:", type(e).__name__, str(e)[:200], flush=True)
            tell(MSG_ASR_FAIL)
            return 1

        stop = data.get("stop") or "complete"
        neurons = data.get("neurons") or 0
        # What this lecture cost is written down whatever the outcome. A run that
        # stops halfway still spent his allowance, and a gate that cannot see that
        # spend starts the next lecture on a promise it cannot keep.
        allowance.record(neurons, minutes=info["duration"] / 60, note=stop)
        if neurons:
            print("lecture cost", neurons, "neurons,", stop, flush=True)

        if not data.get("segments"):
            # Nothing was heard, so there is no PDF to build: say which half
            # failed and, when the log can tell, when the room comes back.
            if stop == "quota":
                room = allowance.room_at(allowance.load(), need)
                when = (MSG_WHEN.format(clock=allowance.clock_ar(room)) + " ") if room else ""
                tell(MSG_ASR_QUOTA.format(when=when))
                return 0
            if stop == "time":
                tell(MSG_TIME_NONE)
                return 0
            tell(MSG_ASR_FAIL)
            return 1

        if mode in ("summary", "spoken"):
            _deliver_summary(bot, chat_id, reply_to, data, cf, acc, work, mode=mode)
            return 0

        paths = transcribe.write_outputs(data, os.path.join(work, "out"), work)
        if stop != "complete":
            covered = data["segments"][-1]["start"]
            caption = (f"تفريغ المحاضرة — الجزء الأول لحد {stamp(covered)} — "
                       f"{len(data['segments'])} مقطع")
            if stop == "quota":
                room = allowance.room_at(allowance.load(), need)
                when = (MSG_WHEN.format(clock=allowance.clock_ar(room)) + " ") if room else ""
                note = MSG_PARTIAL_QUOTA.format(upto=stamp(covered), when=when)
            elif stop == "time":
                note = MSG_PARTIAL_TIME.format(upto=stamp(covered), total=stamp(data["duration"]))
            else:
                note = MSG_PARTIAL_ERROR.format(upto=stamp(covered), total=stamp(data["duration"]))
            bot.send_text(chat_id, note, reply_to)
        else:
            caption = f"تفريغ المحاضرة — {stamp(data['duration'])} — {len(data['segments'])} مقطع"
        bot.send_document(chat_id, paths["pdf"], caption, reply_to)
        print("transcript sent", stop, flush=True)

        if legacy:
            _deliver_summary(bot, chat_id, reply_to, data, cf, acc, work)
        # A partial transcript that arrived is a delivered half, and the failure
        # notice would say "something went wrong" over work that did not go wrong.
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
