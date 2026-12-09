"""Prove the owner gate and the log hygiene without touching Telegram.

Run: python -m bot.selftest
"""
import io
import os
import sys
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
    if "هكمله لما الحصة ترجع" in lec.MSG_PARTIAL:
        failures.append("the partial message still promises a resume the bot cannot do")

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

    logged = buf.getvalue()
    for leak in ("1000000001", "999999", "SECRETFILEID"):
        if leak in logged:
            failures.append(f"log output contains an identifier: {leak}")

    print("\n".join(failures) if failures else "PASS: owner gate holds on text, video, /start, missing config; no identifiers logged")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
