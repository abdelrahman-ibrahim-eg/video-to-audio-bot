/**
 * The front door. Telegram posts an update here, this answers the owner at once
 * and hands the work to a GitHub job, which does the converting and sends the
 * result. A cron trigger dispatches the poll job every five minutes as a sweep
 * for anything the webhook missed.
 *
 * No secret lives in this file: the bot token, the dispatch token, the owner id
 * and the webhook secret all arrive as Worker secrets.
 */

const ACK = "استلمت، بشتغل عليه دلوقتي. هستغرق شوية على حسب طول الفيديو.";

async function dispatch(env, payload) {
  const res = await fetch(`https://api.github.com/repos/${env.REPO}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "video-to-audio-bot",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ event_type: "run_capability", client_payload: payload }),
  });
  return res.status;
}

async function say(env, chatId, text, replyTo) {
  const body = { chat_id: chatId, text };
  if (replyTo) body.reply_parameters = { message_id: replyTo, allow_sending_without_reply: true };
  const res = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return res.status;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/health") return new Response("ok");

    if (request.method !== "POST" || url.pathname !== "/telegram") {
      return new Response("not found", { status: 404 });
    }
    if (!env.TG_SECRET || request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.TG_SECRET) {
      return new Response("forbidden", { status: 403 });
    }

    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("bad json", { status: 400 });
    }

    const msg = update.message || update.channel_post || update.edited_message;
    const chatId = msg && msg.chat && msg.chat.id;
    // Anyone who is not the owner gets a plain 200 and nothing else: no reply,
    // no dispatch, no sign that the bot is live.
    if (!chatId || String(chatId) !== String(env.OWNER_CHAT_ID)) return new Response("ok");

    const text = (msg.text || "").trim();
    const isMedia = !!(msg.video || msg.video_note || msg.animation || msg.audio || msg.document);
    if (isMedia || (text && !text.startsWith("/"))) {
      await say(env, chatId, ACK, msg.message_id);
    }

    const status = await dispatch(env, {
      chat_id: String(chatId),
      capability: "handle_update",
      update,
      ack: false,
    });
    return new Response(`dispatched ${status}`);
  },

  // No scheduled sweep on purpose. Once the webhook is set Telegram refuses
  // getUpdates, so a sweep could only queue a job that waits behind real work
  // and then gets dropped. A missed webhook is not a thing worth a timer.
};
