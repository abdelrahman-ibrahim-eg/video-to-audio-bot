#!/usr/bin/env bash
# Deploy the Telegram front door: a Worker that answers the owner at once and
# hands the work to a GitHub job, plus a five-minute cron sweep.
#
# Everything secret comes from the environment. Nothing secret is stored here.
#   CF_API_TOKEN   Cloudflare token with the "Edit Cloudflare Workers" policy
#   GH_TOKEN       GitHub token allowed to dispatch workflows on REPO
#   BOT_TOKEN      the Telegram bot token
#   TG_SECRET      the secret Telegram must send back on every webhook call
#   OWNER_CHAT_ID  the one chat this bot answers
set -euo pipefail
: "${CF_API_TOKEN:?}" "${GH_TOKEN:?}" "${BOT_TOKEN:?}" "${TG_SECRET:?}" "${OWNER_CHAT_ID:?}"
REPO=${REPO:-abdelrahman-ibrahim-eg/video-to-audio-bot}
NAME=${WORKER_NAME:-video-to-audio-bot}
API=https://api.cloudflare.com/client/v4

cf() { curl -sS -H "Authorization: Bearer $CF_API_TOKEN" -H "Content-Type: application/json" "$@"; }
ok() { jq -r --arg n "$1" 'if .success then $n + ": ok" else $n + ": " + (.errors|tostring) end'; }

ACCOUNT=$(cf "$API/accounts" | jq -r '.result[0].id')
echo "account: ${ACCOUNT:0:6}..."

cf -X PUT "$API/accounts/$ACCOUNT/workers/scripts/$NAME" \
  -F "metadata={\"main_module\":\"worker.js\",\"compatibility_date\":\"2026-12-01\"};type=application/json" \
  -F "worker.js=@bot/worker.js;type=application/javascript+module" | ok script

put_secret() {
  jq -n --arg n "$1" --arg t "$2" '{name:$n,text:$t,type:"secret_text"}' \
    | cf -X PUT "$API/accounts/$ACCOUNT/workers/scripts/$NAME/secrets" -d @- | ok "secret $1"
}
put_secret GH_TOKEN "$GH_TOKEN"
put_secret BOT_TOKEN "$BOT_TOKEN"
put_secret TG_SECRET "$TG_SECRET"
put_secret OWNER_CHAT_ID "$OWNER_CHAT_ID"
put_secret REPO "$REPO"

cf -X PUT "$API/accounts/$ACCOUNT/workers/scripts/$NAME/schedules" \
  -d '{"crons":["*/5 * * * *"]}' | ok cron

SUB=$(cf "$API/accounts/$ACCOUNT/workers/subdomain" | jq -r '.result.subdomain // empty')
if [ -z "$SUB" ]; then
  SUB=$(echo "$REPO" | cut -d/ -f1 | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9-')
  cf -X PUT "$API/accounts/$ACCOUNT/workers/subdomain" -d "{\"subdomain\":\"$SUB\"}" | ok subdomain
fi
URL="https://$NAME.$SUB.workers.dev/telegram"
echo "webhook url: $URL"
echo -n "health: "; curl -sS "https://$NAME.$SUB.workers.dev/health" || true; echo

curl -sS -X POST "https://api.telegram.org/bot$BOT_TOKEN/setWebhook" \
  -H "Content-Type: application/json" \
  -d "{\"url\":\"$URL\",\"secret_token\":\"$TG_SECRET\",\"allowed_updates\":[\"message\",\"edited_message\"]}" \
  | jq -r '"setWebhook ok: " + (.ok|tostring) + " " + (.description // "")'

curl -sS "https://api.telegram.org/bot$BOT_TOKEN/getWebhookInfo" \
  | jq -r '.result | "webhook: \(.url) pending=\(.pending_update_count) last_error=\(.last_error_message // "none")"'
