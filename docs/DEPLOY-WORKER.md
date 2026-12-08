# The front door: a Worker that answers at once

Telegram is the only thing that can tell us a message arrived. Without a public
address the bot can only find out by asking, which is why replies take minutes.
This Worker is that public address.

What it does, in order:

1. Telegram posts an update to `/telegram`. Anything without the right
   `X-Telegram-Bot-Api-Secret-Token` header is refused with a 403.
2. A message from any chat other than `OWNER_CHAT_ID` gets a plain 200 and
   nothing else: no reply, no dispatch, no sign the bot is live.
3. The owner's message is acknowledged straight away, so he sees a reply in
   about a second instead of waiting for a job to boot.
4. The update is handed to a GitHub job (`handle_update`), which converts and
   sends the result.
5. A cron trigger every five minutes dispatches the poll job, so anything the
   webhook missed is still picked up.

Nothing secret is in the repository: the bot token, the dispatch token, the
owner id and the webhook secret are Worker secrets.

## Deploying

Prerequisites: a Cloudflare API token with the "Edit Cloudflare Workers" policy
on the account, a GitHub token that can dispatch on this repo, the bot token,
and a webhook secret (any long random string).

```bash
CF_API_TOKEN=... GH_TOKEN=... BOT_TOKEN=... TG_SECRET=... OWNER_CHAT_ID=... \
  ./scripts/deploy-worker.sh
```

The script prints the script, secrets, cron, the workers.dev address, the health
check, and what Telegram says about the webhook afterwards.

## Checking it works

- `curl https://<name>.<subdomain>.workers.dev/health` answers `ok`.
- `getWebhookInfo` shows the URL with `last_error_message: none`.
- Send a video from the phone: the acknowledgement arrives in about a second,
  then the audio follows when the job finishes.
- A stranger's message changes nothing: no reply and no job in the Actions list.

## Rolling back

`deleteWebhook` on the bot puts it back to polling, which is how it runs today.
Deleting the Worker stops the cron sweep too. Nothing else in the repo changes.
