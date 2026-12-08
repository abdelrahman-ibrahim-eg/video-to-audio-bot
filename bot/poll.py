"""Long-poll Telegram and run the matching capability in this job.

This is the receiver used when the bot runs without a webhook: the job wakes on
a schedule, polls for a few minutes, and handles anything that arrives. The
capability registry below is the single source of truth for what the bot can do;
a webhook front door would route to the same modules.
"""
import importlib
import os
import sys
import time

from bot.telegram import Bot

CAPABILITIES = ["audio"]


def help_text(modules):
    lines = []
    for m in modules:
        lines.extend(getattr(m, "HELP", []))
    return "\n".join(lines) or "ابعتلي فيديو وأنا هرجّعلك الصوت."


def handle(bot, update, modules):
    msg = update.get("message") or update.get("channel_post") or update.get("edited_message")
    if not msg or not msg.get("chat"):
        return
    chat_id = msg["chat"]["id"]
    reply_to = msg.get("message_id")

    if (msg.get("text") or "").strip().startswith("/"):
        bot.send_text(chat_id, help_text(modules), reply_to)
        return

    for name, module in zip(CAPABILITIES, modules):
        hit = module.match(msg)
        if not hit:
            continue
        if hit.get("reply"):
            bot.send_text(chat_id, hit["reply"], reply_to)
            return
        bot.send_text(chat_id, module.ack(), reply_to)
        payload = dict(hit["job"], capability=name, chat_id=chat_id, message_id=reply_to)
        print("running", name, payload, flush=True)
        module.run(payload)
        return

    bot.send_text(chat_id, help_text(modules), reply_to)


def main():
    bot = Bot.from_env()
    if not bot.token:
        print("no BOT_TOKEN", flush=True)
        return 2
    modules = [importlib.import_module(f"bot.capabilities.{name}") for name in CAPABILITIES]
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
                handle(bot, update, modules)
            except Exception as e:
                print("handler error:", repr(e), flush=True)
    print("done polling", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
