"""Decide what this run does, without ever printing the payload.

The event JSON is read from GITHUB_EVENT_PATH. Putting the payload in a step
env var would make the runner echo it into the public Actions log, which is how
a chat id and a file id would leak; reading the file keeps them out.
"""
import json
import os
import sys


def main():
    path = os.environ.get("GITHUB_EVENT_PATH")
    event = {}
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                event = json.load(f)
        except Exception:
            event = {}

    payload = event.get("client_payload") or {}
    inputs = event.get("inputs") or {}

    if not payload and inputs.get("payload"):
        try:
            payload = json.loads(inputs["payload"])
        except Exception:
            payload = {}

    if payload:
        os.environ["PAYLOAD"] = json.dumps(payload)
        from bot import runner
        return runner.main()

    os.environ["POLL_SECONDS"] = str(inputs.get("poll_seconds") or 270)
    from bot import poll
    return poll.main()


if __name__ == "__main__":
    sys.exit(main())
