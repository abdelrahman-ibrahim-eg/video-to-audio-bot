"""Prove the owner gate and the log hygiene without touching Telegram.

Run: python -m bot.selftest
"""
import io
import json
import os
import sys
import tempfile
import time
import urllib.error
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

from bot import allowance, poll


class FakeBot:
    def __init__(self):
        self.sent = []

    def send_text(self, chat_id, text, reply_to=None):
        self.sent.append((chat_id, text))


class FakeCapability:
    HELP = ["help line"]
    ran = []

    def match(self, msg):
        if msg.get("video"):
            return {"job": {"kind": "file", "file_id": msg["video"]["file_id"], "file_size": msg["video"].get("file_size", 0)}}
        return None

    def ack(self):
        return "ack"

    def run(self, payload):
        FakeCapability.ran.append(payload)
        return 0


def update(chat_id, **extra):
    msg = {"chat": {"id": chat_id}, "message_id": 7}
    msg.update(extra)
    return {"update_id": 1, "message": msg}


def main():
    owner = "1000000001"  # a stand-in: the real id lives only in the secret
    failures = []

    bot = FakeBot()
    buf = io.StringIO()
    with redirect_stdout(buf):
        result = poll.handle(bot, update(999999, text="hi"), [FakeCapability()], owner)
    if result != "rejected":
        failures.append(f"stranger text was not rejected (got {result})")
    if bot.sent:
        failures.append("stranger text got a reply")
    if FakeCapability.ran:
        failures.append("stranger text ran a capability")

    bot = FakeBot()
    with redirect_stdout(buf):
        result = poll.handle(bot, update(999999, video={"file_id": "X"}), [FakeCapability()], owner)
    if result != "rejected" or bot.sent or FakeCapability.ran:
        failures.append("stranger video was not rejected")

    bot = FakeBot()
    with redirect_stdout(buf):
        result = poll.handle(bot, update(int(owner), video={"file_id": "SECRETFILEID", "file_size": 10}), [FakeCapability()], owner)
    if result != "ran":
        failures.append(f"owner video was not handled (got {result})")
    if not FakeCapability.ran:
        failures.append("owner video did not run the capability")

    bot = FakeBot()
    with redirect_stdout(buf):
        result = poll.handle(bot, update(int(owner), text="/start"), [FakeCapability()], owner)
    if result != "help" or not bot.sent:
        failures.append("owner /start did not get help")

    with redirect_stdout(buf):
        empty_owner = poll.handle(FakeBot(), update(123, video={"file_id": "X"}), [FakeCapability()], "")
    if empty_owner != "rejected":
        failures.append("missing owner config did not reject")

    # ---- the allowance gate -------------------------------------------------
    # His lecture of 9 December: 86 minutes, about 4,100 neurons. The log holds
    # what Cloudflare measured for the two days before it.
    now = datetime(2026, 12, 9, 13, 38, tzinfo=timezone.utc)
    spent_log = [{"at": datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc), "neurons": 4228.4},
                 {"at": datetime(2026, 12, 8, 17, 0, tzinfo=timezone.utc), "neurons": 4939.6},
                 {"at": datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc), "neurons": 1904.1}]
    if abs(allowance.spent(spent_log, now) - 11072.1) > 1:
        failures.append(f"spent over the rolling day is wrong: {allowance.spent(spent_log, now)}")

    fits, when = allowance.fits(spent_log, 4100, now)
    if fits:
        failures.append("a lecture that cannot finish was allowed to start")
    # 4,228 ages out at 16:00Z, 4,939 at 17:00Z. The first moment 4,100 fits is
    # 17:00Z, which is 7 in the evening in Cairo.
    if not when or when != datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc):
        failures.append(f"the time the room comes back is wrong: {when}")
    elif allowance.clock_ar(when) != "٧ بالليل":
        failures.append(f"the clock time he reads is wrong: {allowance.clock_ar(when)}")

    # Two lectures in one day never fit: the allowance is one lecture's worth.
    fits_two, _ = allowance.fits(spent_log + [{"at": now, "neurons": 4100}], 4100, now)
    if fits_two:
        failures.append("a second lecture on the same day was allowed")

    # Nothing measured yet: the gate must not refuse on a guess.
    fits_empty, _ = allowance.fits([], 4100, now)
    if not fits_empty:
        failures.append("an empty log refused a lecture instead of letting the live check decide")

    # Spend older than the rolling day cannot count against today.
    old = [{"at": now - timedelta(hours=30), "neurons": 9000}]
    fits_old, _ = allowance.fits(old, 4100, now)
    if not fits_old:
        failures.append("spend from two days ago blocked today")

    # A lecture longer than a whole day's allowance can never fit, and must say so
    # by refusing with no time rather than promising one.
    never, never_when = allowance.fits([], 12000, now)
    if never or never_when is not None:
        failures.append("a lecture bigger than a day's allowance got a promise instead of a refusal")

    # A clean day with room takes the lecture.
    room_today = [{"at": now - timedelta(hours=2), "neurons": 1000}]
    fits_ok, _ = allowance.fits(room_today, 4100, now)
    if not fits_ok:
        failures.append("a lecture that fits was refused")

    # The messages he actually reads, filled in the way the lecture fills them.
    from bot.capabilities import lecture as lec
    text = lec.MSG_QUOTA_SHORT.format(need=42, left="ومفيش منها فاضي دلوقتي",
                                      when=lec.MSG_WHEN.format(clock="٧ بالليل") + " ")
    for must in ("42", "٧ بالليل", "مش هينفع أفرّغها"):
        if must not in text:
            failures.append(f"the refusal message is missing {must!r}")
    if "{" in text or "}" in text:
        failures.append("a placeholder was left unfilled in the refusal message")
    if "هكمله لما الحصة ترجع" in lec.MSG_PARTIAL_QUOTA:
        failures.append("the partial message still promises a resume the bot cannot do")

    # ---- what he is told when a run stops halfway ---------------------------
    # Nothing may promise that the bot picks the lecture up again by itself: it
    # never does, so the words say what arrived and what he can send next.
    for name in dir(lec):
        if name.startswith("MSG_") and isinstance(getattr(lec, name), str):
            if "بكرة" in getattr(lec, name):
                failures.append(f"{name} still says the allowance comes back tomorrow")
    when_text = lec.MSG_WHEN.format(clock="٧ بالليل") + " "
    halfway = [
        lec.MSG_PARTIAL_QUOTA.format(upto="١:٢٠:٠٠", when=when_text),
        lec.MSG_PARTIAL_TIME.format(upto="١:٢٠:٠٠", total="١:٢٦:٠٠"),
        lec.MSG_PARTIAL_ERROR.format(upto="١:٢٠:٠٠", total="١:٢٦:٠٠"),
        lec.MSG_ASR_QUOTA.format(when=when_text),
        lec.MSG_TIME_NONE,
        lec.MSG_TOO_LONG,
    ]
    for text in halfway:
        if "{" in text or "}" in text:
            failures.append(f"a placeholder was left unfilled: {text[:40]!r}")
    if "١:٢٠:٠٠" not in halfway[0] or "١:٢٠:٠٠" not in halfway[1]:
        failures.append("a partial message does not say where the transcript stops")
    if "٧ بالليل" not in halfway[3]:
        failures.append("the spent-allowance message gives no clock time")
    # The ceiling he is told about has to be the one the code enforces and the
    # one a day's allowance can actually pay for.
    if lec.LECTURE_MAX_MIN * lec.NEURONS_PER_MINUTE + lec.SUMMARY_BUDGET > lec.NEURONS_PER_DAY:
        failures.append("the stated ceiling needs more than a day's allowance")
    if "٣ ساعات" not in lec.MSG_TOO_LONG:
        failures.append("the too-long message does not state the real limit")

    # The bot describes itself as what it does now, not as what it used to do.
    from bot.capabilities import cover
    help_text = poll.help_text([lec, cover])
    for must in ("الصوت لوحده", "PDF", "ملخص مكتوب", "بصوت", "صورة"):
        if must not in help_text:
            failures.append(f"the help does not mention {must!r}")
    for must in ("التفريغ", "الملخص"):
        if must not in lec.ACK:
            failures.append(f"the acknowledgement does not mention {must!r}")

    # ---- a run that stops early keeps what it heard ------------------------
    from bot.capabilities import transcribe
    if not transcribe._time_up(time.time() - 1) or transcribe._time_up(time.time() + 60) \
            or transcribe._time_up(None):
        failures.append("the time budget check is wrong")

    def fake_error(code, message):
        body = io.BytesIO(json.dumps({"errors": [{"message": message}]}).encode())
        return urllib.error.HTTPError("https://example.invalid", code, "x", {}, body)

    if not transcribe._allowance_error(fake_error(429, "slow down")):
        failures.append("a 429 was not read as a spent allowance")
    if not transcribe._allowance_error(fake_error(400, "you have used up your daily free allocation")):
        failures.append("the allocation message was not read as a spent allowance")
    if transcribe._allowance_error(fake_error(500, "internal error")):
        failures.append("a plain server error was read as a spent allowance")
    if transcribe._allowance_error(RuntimeError("boom")):
        failures.append("a non-HTTP failure was read as a spent allowance")

    # The partial save, end to end over the transcriber's own loop: a run that
    # stops at window three keeps the two windows it heard, and the neurons it
    # spent come back with it so the gate can count them.
    work = tempfile.mkdtemp()
    open(os.path.join(work, "lecture.mp3"), "w").close()
    state = {"n": 0, "raise": None}

    def fake_transcribe(clip, cf, acc):
        state["n"] += 1
        if state["raise"] and state["n"] == 3:
            raise state["raise"]
        return {"transcription_info": {"language": "ar"},
                "usage": {"neurons": 100.0},
                "segments": [{"start": 1.0, "text": "جملة"},
                             {"start": 2.0, "text": "جملة تانية"}]}

    saved = (transcribe._duration, transcribe._pauses, transcribe.subprocess.run,
             transcribe._transcribe)
    transcribe._duration = lambda path: 800.0
    transcribe._pauses = lambda path: []
    transcribe.subprocess.run = lambda *a, **k: None
    transcribe._transcribe = fake_transcribe
    try:
        with redirect_stdout(buf):
            heard = transcribe.lecture("x.mp3", work, "", "")
        state["n"], state["raise"] = 0, fake_error(429, "daily free allocation")
        with redirect_stdout(buf):
            quota = transcribe.lecture("x.mp3", work, "", "")
        state["n"], state["raise"] = 0, RuntimeError("the connection dropped")
        with redirect_stdout(buf):
            broke = transcribe.lecture("x.mp3", work, "", "")
        with redirect_stdout(buf):
            late = transcribe.lecture("x.mp3", work, "", "", deadline=time.time() - 1)
    finally:
        (transcribe._duration, transcribe._pauses, transcribe.subprocess.run,
         transcribe._transcribe) = saved
    if heard["stop"] != "complete" or heard["partial"]:
        failures.append(f"a run that heard everything was marked {heard['stop']!r}")
    if quota["stop"] != "quota" or len(quota["segments"]) != 4 or abs(quota["neurons"] - 200) > 0.01:
        failures.append(f"a spent allowance threw the work away: {quota['stop']!r} "
                        f"{len(quota['segments'])} segments, {quota['neurons']} neurons")
    if broke["stop"] != "error" or len(broke["segments"]) != 4:
        failures.append(f"a dropped window threw the work away: {broke['stop']!r} "
                        f"{len(broke['segments'])} segments")
    if late["stop"] != "time" or late["segments"]:
        failures.append(f"a run past its deadline did not stop: {late['stop']!r} "
                        f"{len(late['segments'])} segments")

    # The whole run, on a lecture that stops halfway: the spend is written down
    # even though no complete transcript exists, and he is told what he got.
    # This is the hole that made a spent run invisible to the next gate.
    from bot.capabilities import lecture as L
    log = os.path.join(tempfile.mkdtemp(), "allowance.json")
    os.environ["ALLOWANCE_LOG"] = log
    src = os.path.join(work, "in.mp4")
    open(src, "w").close()

    class RunBot(FakeBot):
        mtproto = False

        def download_file(self, *a, **k):
            return src

        def send_audio(self, *a, **k):
            self.sent.append(("audio", a[1]))

        def send_document(self, *a, **k):
            self.sent.append(("document", a[1]))

    saved = (L.Bot.from_env, L._info, L._to_audio, L._capacity,
             L.transcribe.lecture, L.transcribe.write_outputs, L.summarize.summarize)
    L.Bot.from_env = staticmethod(lambda: RunBot())
    L._info = lambda path: {"media": True, "audio": True, "duration": 5160.0}
    L._to_audio = lambda s, o, d: (open(o, "w").close() or 5160.0)
    L._capacity = lambda cf, acc, w: None
    L.transcribe.lecture = lambda src, work, cf, acc, **k: {
        "duration": 5160.0, "partial": True, "stop": "quota", "neurons": 1904.1,
        "segments": [{"start": 0.0, "text": "جملة"}, {"start": 3600.0, "text": "جملة"}]}
    L.transcribe.write_outputs = lambda data, out, w, title=None: {"pdf": os.path.join(w, "t.pdf")}
    L.summarize.summarize = lambda data, cf, acc: {"text": "", "neurons": 0, "chunks": 0,
                                                   "partial": True}
    try:
        with redirect_stdout(buf):
            code = L.run({"chat_id": "1", "message_id": 2, "file_id": "F", "file_size": 10,
                          "file_name": "محاضرة.mp4"})
    finally:
        (L.Bot.from_env, L._info, L._to_audio, L._capacity,
         L.transcribe.lecture, L.transcribe.write_outputs, L.summarize.summarize) = saved
        os.environ.pop("ALLOWANCE_LOG", None)
    entries = allowance.load(log)
    if not entries or abs(entries[-1]["neurons"] - 1904.1) > 0.01 or entries[-1]["note"] != "quota":
        failures.append(f"a lecture that stopped halfway did not record its spend: {entries}")
    if code != 0:
        failures.append(f"a half-delivered lecture returned {code} and would fire the failure notice")

    # ---- the summary --------------------------------------------------------
    from bot.capabilities import summarize
    if summarize._strip("```\nنص\n```") != "نص":
        failures.append("a fenced answer was not cleaned")
    lt, gt = chr(60), chr(62)   # built, not typed: the tag is not markup here
    tag = lt + "think" + gt + "أفكر" + lt + "/think" + gt
    if summarize._strip(" " + tag + "الملخص") != "الملخص":
        failures.append("thinking leaked into the summary")
    long_text = " ".join(["جملة رقم %d عن ضغط الدم والأدوية." % i for i in range(600)])
    parts = summarize._chunks(long_text, size=7000)
    if len(parts) < 3:
        failures.append(f"a long transcript was not split: {len(parts)} parts")
    if " ".join(parts).replace(" ", "") != long_text.replace(" ", ""):
        failures.append("splitting the transcript lost text")
    if any(len(p) > 7100 for p in parts):
        failures.append("a part is bigger than the size it was cut to")
    # he reads the summary as a plain message and then hears it, so the model's
    # formatting markers would show up as stars and hashes
    dressed = "## عنوان\n**ACE inhibitors**:\n- يقفل الإنزيم\n* يقلل الـ aldosterone"
    plain = summarize._plain(dressed)
    if any(c in plain for c in "*#`"):
        failures.append("formatting markers survived into the summary")
    if "• يقفل الإنزيم" not in plain or "ACE inhibitors" not in plain:
        failures.append("cleaning the summary lost its words or its bullets")

    # The same bullet twice, one of them cut short: that is what the first real
    # fold-up produced, and he would see it in the first message he reads.
    twice = ("• فرط ضغط الدم الثانوي: أمراض الكلى، الغدد الصماء.\n"
             "• فرط ضغط الدم الثانوي: أمراض الكلى، الغدد الصماء، السمنة، متلازمة كوشينغ.\n"
             "• علاج: حمية وعلاج دوائي.\n"
             "• علاج: حمية وعلاج دوائي.\n")
    once = summarize._dedupe(twice)
    if once.count("فرط ضغط الدم الثانوي") != 1:
        failures.append(f"a repeated heading survived: {once!r}")
    if "متلازمة كوشينغ" not in once:
        failures.append("deduplicating kept the shorter of two lines about the same heading")
    if once.count("علاج:") != 1:
        failures.append("an identical bullet survived")

    # A summary that failed still spent neurons, and the gate reads that log.
    log = os.path.join(tempfile.mkdtemp(), "allowance.json")
    os.environ["ALLOWANCE_LOG"] = log
    original = summarize.summarize
    summarize.summarize = lambda data, cf, acc: {"text": "", "neurons": 77.0,
                                                 "chunks": 0, "partial": True}
    try:
        with redirect_stdout(buf):
            lec._deliver_summary(FakeBot(), 1, None, {"segments": [], "partial": True}, "", "", "/tmp")
    finally:
        summarize.summarize = original
        os.environ.pop("ALLOWANCE_LOG", None)
    entries = allowance.load(log)
    if not entries or abs(entries[-1]["neurons"] - 77) > 0.01:
        failures.append("a failed summary did not write down what it spent")

    logged = buf.getvalue()
    for leak in ("1000000001", "999999", "SECRETFILEID"):
        if leak in logged:
            failures.append(f"log output contains an identifier: {leak}")

    print("\n".join(failures) if failures else "PASS: owner gate holds on text, video, /start, missing config; no identifiers logged")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
