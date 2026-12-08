"""Entry point for one job: run the capability the Worker asked for.

The Worker sends {"capability": "audio", ...} in the dispatch payload; each
capability is a module here with a run(payload) function. Adding a feature means
adding a module and nothing else on this side.
"""
import importlib
import json
import os
import sys


def main():
    raw = os.environ.get("PAYLOAD") or "{}"
    payload = json.loads(raw)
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
