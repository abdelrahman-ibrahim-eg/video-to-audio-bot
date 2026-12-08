"""One job that answers both questions at once.

First: which platforms can this runner fetch a link from?
Second: will a third party fetch YouTube for us, since our IP is blocked?

Prints evidence only. Sends nothing to the owner, prints no link or id.
"""
import subprocess


def run(payload):
    print("==== part 1: platforms, direct from this runner", flush=True)
    v = subprocess.run(["yt-dlp", "--version"], capture_output=True, text=True).stdout.strip()
    print("yt-dlp", v, flush=True)
    from bot import linkcheck
    linkcheck.run(payload)
    print("==== part 2: does a third party fetch it for us", flush=True)
    from bot.capabilities import relay
    relay.run(payload)
    print("==== survey done", flush=True)
    return 0
