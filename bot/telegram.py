"""Thin wrapper around the two ways this bot can talk to Telegram.

* Telethon (MTProto, needs TG_API_ID + TG_API_HASH): any file size, up to 2 GB.
* Cloud Bot API over HTTPS: works with the bot token alone, but Telegram only
  lets a bot download files up to 20 MB that way.

Both paths are hidden behind this class so a capability never cares which one
is active.
"""
import json
import os
import shutil
import urllib.parse
import urllib.request
from contextlib import contextmanager


class Bot:
    def __init__(self, token, api_id="", api_hash="", dry=False):
        self.token = token
        self.api_id = api_id
        self.api_hash = api_hash
        self.dry = dry

    @classmethod
    def from_env(cls):
        return cls(
            token=os.environ.get("BOT_TOKEN", "").strip(),
            api_id=os.environ.get("TG_API_ID", "").strip(),
            api_hash=os.environ.get("TG_API_HASH", "").strip(),
            dry=os.environ.get("DRY_RUN") == "1",
        )

    @property
    def api(self):
        return f"https://api.telegram.org/bot{self.token}"

    @property
    def mtproto(self):
        # api_id must be the numeric id from my.telegram.org; anything else
        # falls back to the cloud Bot API instead of crashing.
        return bool(self.api_id.isdigit() and self.api_hash)

    # ---- plain HTTP Bot API -------------------------------------------------
    def _http(self, method, data=None, timeout=60):
        body = None
        headers = {}
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.api}/{method}", data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())

    def send_text(self, chat_id, text, reply_to=None):
        if self.dry:
            # Never the text itself: a dry run may be printing a summary, and
            # this log is public.
            print(f"[dry] text -> {chat_id}: {len(text)} chars", flush=True)
            return
        payload = {"chat_id": chat_id, "text": text}
        if reply_to:
            payload["reply_to_message_id"] = reply_to
        try:
            self._http("sendMessage", payload)
        except Exception as e:  # a failed courtesy message must not kill the job
            print("sendMessage failed:", e, flush=True)

    def send_audio(self, chat_id, path, title, duration, reply_to=None, thumbnail=None):
        if self.dry:
            print(f"[dry] audio -> {chat_id}: {path} {os.path.getsize(path)}B {int(duration)}s", flush=True)
            return
        if self.mtproto:
            from telethon.tl.types import DocumentAttributeAudio
            with self.connected() as client:
                client.send_file(
                    chat_id,
                    path,
                    attributes=[DocumentAttributeAudio(duration=int(duration), title=title[:64], voice=False)],
                    thumb=thumbnail,
                    reply_to=reply_to,
                    force_document=False,
                )
            return
        boundary = "----botform"
        parts = []

        def field(k, v):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())

        field("chat_id", chat_id)
        if reply_to:
            field("reply_to_message_id", reply_to)
        field("duration", int(duration))
        field("title", title[:64])
        if thumbnail:
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="thumbnail"; filename="cover.jpg"\r\n'
                f"Content-Type: image/jpeg\r\n\r\n".encode()
            )
            with open(thumbnail, "rb") as f:
                parts.append(f.read())
            parts.append(b"\r\n")
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="audio"; filename="audio.ogg"\r\n'
            f"Content-Type: audio/ogg\r\n\r\n".encode()
        )
        with open(path, "rb") as f:
            parts.append(f.read())
        parts.append(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            f"{self.api}/sendAudio",
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.loads(r.read().decode())
        if not res.get("ok"):
            raise RuntimeError(f"sendAudio: {res}")

    def send_document(self, chat_id, path, caption="", reply_to=None):
        """Send a file as a document. The PDF is small, so the Bot API path is
        enough even when MTProto is configured; keep one route that always works."""
        if self.dry:
            print(f"[dry] document -> {chat_id}: {path} {os.path.getsize(path)}B", flush=True)
            return
        boundary = "----botdoc"
        parts = []

        def field(k, v):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())

        field("chat_id", chat_id)
        if reply_to:
            field("reply_to_message_id", reply_to)
        if caption:
            field("caption", caption[:1000])
        name = os.path.basename(path)
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
            f"Content-Type: application/pdf\r\n\r\n".encode()
        )
        with open(path, "rb") as f:
            parts.append(f.read())
        parts.append(f"\r\n--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            f"{self.api}/sendDocument",
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.loads(r.read().decode())
        if not res.get("ok"):
            raise RuntimeError(f"sendDocument: {res}")

    def download_file(self, file_id, dest_dir, chat_id=None, message_id=None):
        """Fetch a file the user sent to the bot. Returns a local path.

        The message itself is the reliable route: a bot file id does not always
        resolve to media, but the message the bot received can be downloaded
        directly. The file id stays as a fallback for older callers.
        """
        if self.dry:
            print(f"[dry] would download into {dest_dir}", flush=True)
            return None
        if self.mtproto:
            from telethon import utils
            with self.connected() as client:
                media = None
                if chat_id and message_id:
                    try:
                        msg = client.get_messages(int(chat_id), ids=int(message_id))
                        if getattr(msg, "media", None):
                            media = msg
                            print("mtproto: downloading the message itself", flush=True)
                        else:
                            print("mtproto: message has no media", flush=True)
                    except Exception as e:
                        print("mtproto: get_messages failed", type(e).__name__, str(e)[:160], flush=True)
                if media is None and file_id:
                    resolved = utils.resolve_bot_file_id(file_id)
                    print("mtproto media:", type(resolved).__name__ if resolved else None, flush=True)
                    media = resolved
                if media is None:
                    raise RuntimeError("MTProto could not resolve the media")
                path = client.download_media(media, file=os.path.join(dest_dir, "input"))
                print("mtproto download returned:", "a path" if path else "None", flush=True)
                if not path:
                    raise RuntimeError("MTProto download produced no file")
                return path
        info = self._http(f"getFile?file_id={urllib.parse.quote(file_id)}")
        if not info.get("ok"):
            raise RuntimeError(f"getFile refused: {info}")
        file_path = info["result"]["file_path"]
        dest = os.path.join(dest_dir, "input.bin")
        with urllib.request.urlopen(f"https://api.telegram.org/file/bot{self.token}/{file_path}", timeout=600) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        return dest

    @contextmanager
    def connected(self):
        """A signed-in Telethon client. Sign in explicitly: entering the client
        without a token makes Telethon prompt for a phone number and hang."""
        from telethon.sync import TelegramClient  # sync wrappers; without this every call returns a coroutine
        client = TelegramClient("bot-session", int(self.api_id), self.api_hash)
        client.start(bot_token=self.token)
        try:
            yield client
        finally:
            try:
                client.disconnect()
            except Exception:
                pass
