/** Owner-only Telegram front door. Menus and selections need no extra storage. */
const MODES = [['pdf', 'تفريغ في ملف'], ['summary', 'تلخيص مكتوب'], ['spoken', 'تلخيص صوتي'], ['audio', 'أوديو بس']];
// A new capability gets a registry row and a matching job implementation.
// Keep callbacks short ASCII identifiers and at most 2 buttons per row.
if (MODES.length > 100 || MODES.some(([id]) => !/^[a-z][a-z0-9_]{0,23}$/.test(id))) {
  throw new Error('Invalid inline menu registry');
}
const VALID = new Set(MODES.map(([id]) => id));
const FILE_PROMPT = 'عايز أعمل إيه في الملف ده؟';
const HOME_PROMPT = 'اختار اللي عايزه، أو ابعت الملف الأول.';
const REQUEST = 'ابعت الملف ردّ على الرسالة دي عشان أعمل: ';
const WAIT = 'تمام، طلبك دخل الدور.';
const DISPATCH_FAIL = 'مقدرتش أبدأ الطلب. دوس على الزر تاني.';
const GONE = 'مش لاقي الملف المرتبط بالزر ده. ابعته تاني لو سمحت.';

function media(msg) {
  for (const type of ['voice', 'audio', 'video', 'video_note', 'animation', 'document']) {
    const f = msg?.[type];
    if (!f?.file_id || (type === 'document' && !/^(audio|video)\//.test(f.mime_type || ''))) continue;
    return f;
  }
  return null;
}

async function telegram(env, method, body) {
  const r = await fetch(`https://api.telegram.org/bot${env.BOT_TOKEN}/${method}`, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  });
  return r.ok && (await r.json()).ok === true;
}

function say(env, chat_id, text, replyTo, reply_markup) {
  const body = {chat_id, text};
  if (replyTo) body.reply_parameters = {message_id: replyTo};
  if (reply_markup) body.reply_markup = reply_markup;
  return telegram(env, 'sendMessage', body);
}

function menu(env, msg, file = false) {
  const data = mode => file ? `file:${msg.message_id}:${mode}` : `menu:${mode}`;
  const buttons = MODES.map(([id, text]) => ({text, callback_data: data(id)}));
  const rows = [];
  for (let i = 0; i < buttons.length; i += 2) rows.push(buttons.slice(i, i + 2));
  return say(env, msg.chat.id, file ? FILE_PROMPT : HOME_PROMPT, msg.message_id,
    {inline_keyboard: rows});
}

async function dispatch(env, payload) {
  try {
    const res = await fetch(`https://api.github.com/repos/${env.REPO}/dispatches`, {
      method: 'POST',
      headers: {Authorization: `Bearer ${env.GH_TOKEN}`, Accept: 'application/vnd.github+json',
        'User-Agent': 'video-to-audio-bot', 'Content-Type': 'application/json'},
      body: JSON.stringify({event_type: 'run_capability', client_payload: payload}),
    });
    return res.status === 204;
  } catch {
    return false;
  }
}

function same(a, b) { return a != null && b != null && String(a) === String(b); }
function owned(msg, env) { return same(msg?.chat?.id, env.OWNER_CHAT_ID) && same(msg?.from?.id, env.OWNER_CHAT_ID); }
function botMessage(msg, env) { return msg?.from?.is_bot === true && same(msg.from.id, env.BOT_TOKEN.split(':')[0]); }

async function start(env, msg, mode) {
  const f = media(msg);
  if (!f) return false;
  if ((f.file_size || 0) > 2000 * 1024 * 1024) {
    await say(env, msg.chat.id, 'الملف ده أكبر من ٢ جيجا. جرّب تبعت نسخة أصغر.', msg.message_id);
    return true;
  }
  return dispatch(env, {capability: 'lecture', mode, chat_id: String(msg.chat.id), message_id: msg.message_id,
    file_id: f.file_id, file_size: f.file_size || 0, file_name: f.file_name || msg.caption || 'المحاضرة'});
}

async function callback(env, query) {
  const msg = query.message;
  if (!same(query.from?.id, env.OWNER_CHAT_ID) || !same(msg?.chat?.id, env.OWNER_CHAT_ID) || !query.id) return;
  const ack = text => telegram(env, 'answerCallbackQuery', {callback_query_id: query.id, ...(text ? {text} : {})});
  if (!botMessage(msg, env)) return ack(GONE);
  const choice = /^menu:([a-z][a-z0-9_]{0,23})$/.exec(query.data || '');
  if (choice && VALID.has(choice[1]) && msg.text === HOME_PROMPT) {
    await ack();
    return say(env, msg.chat.id, REQUEST + MODES.find(([id]) => id === choice[1])[1], msg.message_id,
      {force_reply: true, selective: true});
  }
  const job = /^file:([1-9][0-9]{0,14}):([a-z][a-z0-9_]{0,23})$/.exec(query.data || '');
  const original = msg.reply_to_message;
  if (!job || !VALID.has(job[2]) || msg.text !== FILE_PROMPT || !owned(original, env) || !same(original.message_id, job[1]) || !media(original)) return ack(GONE);
  const accepted = await start(env, original, job[2]);
  return ack(accepted ? WAIT : DISPATCH_FAIL);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === 'GET' && url.pathname === '/health') return new Response('ok');
    if (request.method !== 'POST' || url.pathname !== '/telegram') return new Response('not found', {status: 404});
    if (!env.TG_SECRET || request.headers.get('X-Telegram-Bot-Api-Secret-Token') !== env.TG_SECRET) return new Response('forbidden', {status: 403});
    let update;
    try { update = await request.json(); } catch { return new Response('bad json', {status: 400}); }
    if (!update || typeof update !== 'object') return new Response('ok');
    if (update.callback_query) {
      await callback(env, update.callback_query);
      return new Response('ok');
    }
    const msg = update.message;
    if (!owned(msg, env)) return new Response('ok');
    if (media(msg)) {
      const original = msg.reply_to_message;
      const choice = botMessage(original, env) && MODES.find(([, label]) => original.text === REQUEST + label)?.[0];
      // Always leave controls attached to this specific upload, including after a preselection.
      const rendered = await menu(env, msg, true);
      if (rendered && VALID.has(choice)) {
        const accepted = await start(env, msg, choice);
        await say(env, msg.chat.id, accepted ? WAIT : DISPATCH_FAIL, msg.message_id);
      }
    } else if (msg.photo && msg.reply_to_message?.audio) {
      const accepted = await dispatch(env, {chat_id: String(msg.chat.id), capability: 'handle_update', update, ack: false});
      if (!accepted) await say(env, msg.chat.id, 'مقدرتش أضيف الصورة دلوقتي. جرّب تاني.', msg.message_id);
    } else {
      await menu(env, msg);
    }
    return new Response('ok');
  },
};
