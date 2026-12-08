"""Prove the owner gate and the log hygiene without touching Telegram.

Run: python -m bot.selftest
"""
import io
import os
import sys
from contextlib import redirect_stdout

from bot import poll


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

    logged = buf.getvalue()
    for leak in ("1000000001", "999999", "SECRETFILEID"):
        if leak in logged:
            failures.append(f"log output contains an identifier: {leak}")

    print("\n".join(failures) if failures else "PASS: owner gate holds on text, video, /start, missing config; no identifiers logged")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
