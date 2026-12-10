"""Long-poll Telegram and run the matching capability in this job.

This is the receiver used when the bot runs without a webhook: the job wakes on
a schedule, polls for a few minutes, and handles anything that arrives. The
capability registry below is the single source of truth for what the bot can do;
a webhook front door would route to the same modules.

This bot is single-user. OWNER_CHAT_ID is the only chat it will answer: every
other chat is dropped before any capability runs, so a stranger cannot spend the
owner's free allowances. Nothing that identifies a chat or a file is printed,
because the repository and its Actions logs are public.
"""
import importlib
import os
import sys
import time

from bot.telegram import Bot

# Order matters only for the help text: the lecture line lists what a lecture
# brings back, and the cover line is the last thing in that list.
CAPABILITIES = ["lecture", "cover"]


def owner_chat():
    return os.environ.get("OWNER_CHAT_ID", "").strip()


def help_text(modules):
    lines = []
    for m in modules:
        lines.extend(getattr(m, "HELP", []))
    return "\n".join(lines) or "ابعتلي فيديو وأنا هرجّعلك الصوت."


def is_owner(chat_id, owner):
    return bool(owner) and str(chat_id) == str(owner)


def handle(bot, update, modules, owner, ack=True):
    msg = update.get("message") or update.get("channel_post") or update.get("edited_message")
    if not msg or not msg.get("chat"):
        return "skipped"
    chat_id = msg["chat"]["id"]
    if not is_owner(chat_id, owner):
        # Silent: no reply, no capability, nothing that reveals the bot is live.
        print("dropped an update from a chat that is not the owner", flush=True)
        return "rejected"
    reply_to = msg.get("message_id")

    if (msg.get("text") or "").strip().startswith("/"):
        bot.send_text(chat_id, help_text(modules), reply_to)
        return "help"

    for name, module in zip(CAPABILITIES, modules):
        hit = module.match(msg)
        if not hit:
            continue
        if hit.get("reply"):
            bot.send_text(chat_id, hit["reply"], reply_to)
            return "refused"
        if ack:
            bot.send_text(chat_id, module.ack(), reply_to)
        payload = dict(hit["job"], capability=name, chat_id=chat_id, message_id=reply_to)
        module.run(payload)
        return "ran"

    bot.send_text(chat_id, help_text(modules), reply_to)
    return "help"


def main():
    owner = owner_chat()
    if not owner:
        print("OWNER_CHAT_ID is not set; refusing to run an open bot", flush=True)
        return 2
    bot = Bot.from_env()
    if not bot.token:
        print("no BOT_TOKEN", flush=True)
        return 2
    modules = [importlib.import_module(f"bot.capabilities.{name}") for name in CAPABILITIES]
    # With a webhook set, Telegram refuses getUpdates and the front door does the
    # work instead. Report what is pending and stop, so a scheduled sweep stays
    # green and still tells us if deliveries are backing up.
    try:
        info = bot._http("getWebhookInfo")
        hook = (info.get("result") or {}).get("url") or ""
        if hook:
            pending = (info.get("result") or {}).get("pending_update_count")
            last = (info.get("result") or {}).get("last_error_message")
            print(f"a webhook is set; polling is off. pending={pending} last_error={last}", flush=True)
            return 0
    except Exception as e:
        print("could not read webhook info:", repr(e), flush=True)

    seconds = float(os.environ.get("POLL_SECONDS", "270"))
    deadline = time.time() + seconds
    offset = None
    print(f"polling for {seconds:.0f}s", flush=True)
    while time.time() < deadline:
        params = {"timeout": 20, "allowed_updates": ["message", "channel_post"]}
        if offset is not None:
            params["offset"] = offset
        try:
            res = bot._http("getUpdates", params, timeout=40)
        except Exception as e:
            print("getUpdates failed:", repr(e), flush=True)
            time.sleep(5)
            continue
        for update in res.get("result", []):
            offset = update["update_id"] + 1
            try:
                handle(bot, update, modules, owner)
            except Exception as e:
                print("handler error:", repr(e), flush=True)
    print("done polling", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
