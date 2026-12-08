"""Why did the MTProto download produce nothing?

Two routes are worth trying and this measures both, without printing the file
id: resolving the bot file id into media, and asking Telegram for the message
itself by chat and message id. Whichever works becomes the download path.
"""
import os
import subprocess

from bot.telegram import Bot


def run(payload):
    import telethon
    from telethon import utils

    bot = Bot.from_env()
    fid = payload.get("file_id") or ""
    chat_id = int(payload.get("chat_id") or 0)
    msg_id = int(payload.get("message_id") or 0)
    print("telethon", telethon.__version__, "file_id len", len(fid), "prefix", fid[:6], flush=True)

    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "probe")
    os.makedirs(work, exist_ok=True)

    media = None
    try:
        media = utils.resolve_bot_file_id(fid)
        print("resolve_bot_file_id ->", type(media).__name__ if media else None, flush=True)
    except Exception as e:
        print("resolve_bot_file_id raised", type(e).__name__, str(e)[:160], flush=True)

    with bot.connected() as client:
        if media:
            try:
                p = client.download_media(media, file=os.path.join(work, "by_id"))
                print("by_id ->", os.path.getsize(p) if p else None, flush=True)
            except Exception as e:
                print("by_id raised", type(e).__name__, str(e)[:160], flush=True)
        try:
            msgs = client.get_messages(chat_id, ids=msg_id)
            print("get_messages ->", type(msgs).__name__, "has_media", bool(getattr(msgs, "media", None)), flush=True)
            if getattr(msgs, "media", None):
                p = client.download_media(msgs, file=os.path.join(work, "by_msg"))
                print("by_msg ->", os.path.getsize(p) if p else None, flush=True)
        except Exception as e:
            print("get_messages raised", type(e).__name__, str(e)[:200], flush=True)
    return 0
