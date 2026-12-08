"""One update handed straight from the webhook front door.

The Worker forwards the raw Telegram update; this runs exactly the matching
logic the poller uses, so there is one place that decides what a message means.
The Worker has already sent the acknowledgement, so this stays quiet until it
has something real to say.
"""
import importlib
import os

from bot import poll
from bot.telegram import Bot


def run(payload):
    update = payload.get("update") or {}
    owner = os.environ.get("OWNER_CHAT_ID", "").strip()
    if not owner:
        print("OWNER_CHAT_ID is not set; refusing", flush=True)
        return 2
    bot = Bot.from_env()
    modules = [importlib.import_module(f"bot.capabilities.{name}") for name in poll.CAPABILITIES]
    result = poll.handle(bot, update, modules, owner, ack=bool(payload.get("ack", True)))
    print("handled:", result, flush=True)
    return 0
