"""Diagnostic: prove the MTProto credentials work and a file download really runs."""
import os

from bot.telegram import Bot


def run(payload):
    bot = Bot.from_env()
    print("token set:", bool(bot.token), "| api_id numeric:", bot.api_id.isdigit(), "| mtproto:", bot.mtproto, flush=True)
    if not bot.mtproto:
        print("MTProto unavailable, would fall back to the 20 MB Bot API path", flush=True)
        return 1
    chat_id = payload.get("chat_id")
    with bot._client() as client:
        client.start(bot_token=bot.token)
        me = client.get_me()
        print("logged in as:", me.username, me.id, flush=True)
        for m in client.get_messages(chat_id, limit=10):
            if not m.media:
                continue
            path = client.download_media(m, file="/tmp/dl")
            size = os.path.getsize(path) if path else 0
            print("downloaded message", m.id, "->", path, size, "bytes", flush=True)
            return 0
    print("no media found in the chat to download", flush=True)
    return 1
