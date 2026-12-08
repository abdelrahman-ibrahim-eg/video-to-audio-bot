"""Send a file that an earlier run left behind.

The artifact is the hand-off point: a run builds the transcript, keeps it, and
this picks it up and sends it. Kept separate so a delivery that failed can be
retried without transcribing the lecture again, which would cost the daily
allowance twice.
"""
import json
import os
import urllib.error
import urllib.request
import zipfile

from bot.telegram import Bot


def run(payload):
    bot = Bot.from_env()
    chat_id = int(payload["chat_id"])
    reply_to = payload.get("message_id")
    artifact_id = payload["artifact_id"]
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    work = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "deliver")
    os.makedirs(work, exist_ok=True)

    url = f"https://api.github.com/repos/{repo}/actions/artifacts/{artifact_id}/zip"

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None  # the blob host rejects the Authorization header

    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "User-Agent": "video-to-audio-bot"})
    zip_path = os.path.join(work, "artifact.zip")
    try:
        urllib.request.build_opener(NoRedirect).open(req, timeout=60)
        raise RuntimeError("expected a redirect to the artifact blob")
    except urllib.error.HTTPError as e:
        location = e.headers.get("Location")
        if not location:
            print("no artifact download location; is the artifact still there?", flush=True)
            return 1
        with urllib.request.urlopen(location, timeout=300) as r, open(zip_path, "wb") as f:
            f.write(r.read())

    pdf = None
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            if name.endswith("transcript.pdf"):
                pdf = os.path.join(work, "transcript.pdf")
                with z.open(name) as src, open(pdf, "wb") as dst:
                    dst.write(src.read())
                break
        data = None
        for name in z.namelist():
            if name.endswith("transcript.json"):
                data = json.loads(z.read(name).decode("utf-8"))
                break
    if not pdf:
        print("the artifact has no transcript.pdf in it", flush=True)
        return 1

    from bot.arabic_pdf import stamp
    caption = payload.get("caption") or ""
    if not caption and data:
        caption = f"تفريغ المحاضرة — {stamp(data['duration'])} — {len(data['segments'])} مقطع"
    bot.send_document(chat_id, pdf, caption, reply_to)
    print("sent transcript.pdf", os.path.getsize(pdf), "bytes", flush=True)
    return 0
