// Cloudflare Worker: the bot's front door.
//
// Telegram posts every update here. The Worker checks the webhook secret, sends
// an instant acknowledgement, and hands the real work to a GitHub Actions job
// (the runner has ffmpeg, the Worker does not).
//
// Adding a new feature to the bot:
//   1. add a capability object to CAPABILITIES below (id, help, match),
//   2. add bot/capabilities/<id>.py in the repo,
//   3. add "<id>" to JOBS in the workflow if it needs its own job name.
// Nothing else here changes.

const MAX_BYTES = 2000 * 1024 * 1024; // hard Telegram ceiling for a bot

const audioCapability = {
  id: "audio",
  help: [
    "ابعتلي فيديو وأنا هرجّعلك الصوت بس، جاهز تسمعه.",
    "",
    "• حوّل الفيديو من الجاليري وابعته هنا زي أي فيديو.",
    "• أو ابعت لينك مباشر لملف فيديو.",
    "",
    "بشتغل على أي طول فيديو، بس كل ما يبقى أطول التحويل ياخد وقت أطول.",
  ],
  match(msg) {
    const file = pickMedia(msg);
    if (file) {
      return {
        job: {
          kind: "file",
          file_id: file.file_id,
          file_size: file.file_size || 0,
          file_name: file.file_name || msg.caption || "",
          duration: file.duration || 0,
        },
      };
    }
    if (msg.text) {
      const url = firstUrl(msg.text);
      if (url) return { job: { kind: "url", url } };
    }
    return null;
  },
};

const CAPABILITIES = [audioCapability];

function pickMedia(msg) {
  const candidates = [msg.video, msg.video_note, msg.animation, msg.audio, msg.document];
  for (const f of candidates) {
    if (!f || !f.file_id) continue;
    if (msg.document && f.mime_type && !/^(video|audio)\//.test(f.mime_type)) continue;
    return f;
  }
  return null;
}

function firstUrl(text) {
  const m = text.match(/https?:\/\/\S+/i);
  return m ? m[0] : null;
}

function helpText() {
  return CAPABILITIES.flatMap((c) => c.help).join("\n");
}

async function tg(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return r.json().catch(() => ({}));
}

async function dispatch(env, payload) {
  const r = await fetch(`https://api.github.com/repos/${env.GH_REPO}/dispatches`, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "video-to-audio-bot",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ event_type: "run_capability", client_payload: payload }),
  });
  if (!r.ok) throw new Error(`dispatch ${r.status}: ${(await r.text()).slice(0, 300)}`);
}

async function handle(update, env) {
  const msg = update.message || update.channel_post || update.edited_message;
  if (!msg || !msg.chat) return;
  const chatId = msg.chat.id;
  const reply = (text) => tg(env, "sendMessage", { chat_id: chatId, text, reply_to_message_id: msg.message_id });

  if (msg.text && msg.text.trim().startsWith("/")) return reply(helpText());

  for (const cap of CAPABILITIES) {
    const hit = cap.match(msg);
    if (!hit) continue;

    if (hit.job.kind === "file" && hit.job.file_size > MAX_BYTES) {
      return reply("الفيديو ده أكبر من ٢ جيجا، وده أكبر حجم تليجرام بيسمح بيه. لو تقدر تجيبه بجودة أقل أو مقسّم جزئين، هرجّعلك صوت كل جزء.");
    }

    await reply("استلمت الفيديو، بحوّله دلوقتي. هستغرق شوية على حسب طوله.");
    try {
      await dispatch(env, { ...hit.job, capability: cap.id, chat_id: chatId, message_id: msg.message_id });
    } catch (e) {
      console.log("dispatch failed:", String(e));
      await reply("حصلت مشكلة عندي وأنا بستلم الفيديو. جرّب تبعته تاني بعد شوية.");
    }
    return;
  }

  return reply(helpText());
}

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("ok");
    const secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
    if (!env.WEBHOOK_SECRET || secret !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    let update;
    try {
      update = await request.json();
    } catch {
      return new Response("ok");
    }
    try {
      await handle(update, env);
    } catch (e) {
      console.log("handle error:", String(e));
    }
    return new Response("ok");
  },
};
