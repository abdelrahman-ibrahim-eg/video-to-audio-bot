"""Entry point for one job: run the capability the Worker asked for.

The Worker sends {"capability": "audio", ...} in the dispatch payload; each
capability is a module here with a run(payload) function. Adding a feature means
adding a module and nothing else on this side.

Every dispatched job is checked against OWNER_CHAT_ID before anything runs: the
repository is public, so the dispatch route must be as closed as the poller.
"""
import importlib
import json
import os
import sys


def main():
    raw = os.environ.get("PAYLOAD") or "{}"
    payload = json.loads(raw)
    owner = os.environ.get("OWNER_CHAT_ID", "").strip()
    chat_id = payload.get("chat_id")
    if not owner or str(chat_id) != str(owner):
        print("rejected: this job is not for the owner's chat", flush=True)
        return 3
    name = payload.get("capability") or os.environ.get("CAPABILITY") or ""
    if not name:
        print("no capability in payload", flush=True)
        return 2
    try:
        module = importlib.import_module(f"bot.capabilities.{name}")
    except ModuleNotFoundError:
        print(f"unknown capability: {name}", flush=True)
        return 2
    return module.run(payload) or 0


if __name__ == "__main__":
    sys.exit(main())
