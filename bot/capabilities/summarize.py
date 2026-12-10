"""The transcript -> a summary he can read in a minute.

The lecture is spoken Arabic with English medical terms in it, and it runs for
an hour and a half. The text is cut into parts, each part is summarised, and the
parts are folded into one summary: one call over the whole transcript would be
cheaper but a bad answer costs more than the neurons, and a part that fails
leaves the rest of the lecture intact. Nothing is invented: every prompt says to
use only what the transcript says, because a summary that quietly adds a drug or
a dose is worse than no summary.

The cost is measured, not guessed: the API returns what each call spent, and the
total goes into the same allowance log the gate reads before the next lecture.
"""
import json
import re
import urllib.error
import urllib.request

# Chosen by running the real prompt through this account's models, not from the
# pricing page: the qwen3 30B the price list still shows is not in the catalog at
# all ("Model not found"), gemma-4 and glm-4.7-flash spend the whole answer
# budget thinking and return nothing, and this one answers, keeps every English
# drug name, and costs about fifty neurons for a three-thousand-character part.
MODEL = "@cf/mistralai/mistral-small-3.1-24b-instruct"
CHUNK = 7000          # characters of transcript per call
CHUNK_TOKENS = 420    # what one part's summary may spend on its answer
MERGE_TOKENS = 700    # and the final one
# He reads this on a phone between shifts, so it has to be a minute's reading,
# and the spoken version a couple of minutes. Past this, the model is asked once
# more to cut, because a summary nobody finishes is not a summary.
HARD_CHARS = 2000
# Published rates for this model, used only if the response omits the number.
IN_RATE, OUT_RATE = 31876 / 1e6, 50488 / 1e6

SYSTEM = ("انت بتلخّص محاضرات لطالب صيدلة مصري. اكتب بعربي واضح ومبسط، "
          "وسيب المصطلحات العلمية وأسماء الأدوية بالإنجليزي زي ما اتقالت في المحاضرة. "
          "مفيش مقدمة، ومفيش كلام عن نفسك، ومفيش أي معلومة مش موجودة في النص.")

PART = ("دي الجزء {i} من {n} من تفريغ محاضرة. لخّص الجزء ده في نقاط مختصرة، "
        "وخلّي بالك من الأرقام وأسماء الأدوية والمصطلحات المهمة. "
        "استخدم اللي في النص بس، ومتضيفش حاجة من عندك.")

MERGE = ("دي ملخصات أجزاء محاضرة واحدة، بالترتيب. اجمعهم في ملخص واحد منظم: "
         "عناوين قصيرة، وتحتها نقاط، والأرقام وأسماء الأدوية والمصطلحات تفضل زي ما هي. "
         "الطول في حدود ٢٠٠ كلمة، وابدأ بالملخص على طول من غير مقدمة. "
         "الملخص ده حد هيقراه في دقيقة وهو ماشي، فمتحطش أي حاجة مش ضرورية.")

SHORTER = ("الملخص ده طويل. اختصره في حدود ٢٠٠ كلمة: سيب الأرقام وأسماء الأدوية والمصطلحات "
           "زي ما هي، وشيل أي كلام ممكن يستغنى عنه، وارجّع الملخص بس من غير مقدمة.")


def _error_message(e):
    """The service's own words about the failure, never the raw body: a service
    may echo the request back, and the request holds his lecture."""
    try:
        data = json.loads(e.read()[:2000].decode("utf-8", "replace"))
    except Exception:
        return "(no message)"
    errors = data.get("errors") or []
    if isinstance(errors, list) and errors:
        return str((errors[0] or {}).get("message") or "")[:200]
    return str(data.get("message") or data.get("error") or "")[:200]


def _strip(text):
    """Answers arrive dressed: a fence around the good part, or the model
    thinking out loud before it answers. The fence comes off and the thinking
    goes; the summary itself is kept."""
    text = text or ""
    text = re.sub(r"(?s)```[a-zA-Z]*\s*\n?(.*?)```", r"\1", text)
    text = re.sub(r"(?s)<?think(?:ing)?>.*?</think>", "", text)
    return text.strip()


def _plain(text):
    """The summary is read on a phone as a plain message and then read out
    loud, so the formatting the model adds would show up as stars and hashes.
    The markers come off and the bullets become a dot; the words stay."""
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", text or "")
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"(?m)^\s*[-*\u2022]\s+", "\u2022 ", text)
    text = re.sub(r"[ \t]+(?=\n)", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _norm(text):
    """The same words in the shapes Arabic writes them in, for comparing lines."""
    text = re.sub(r"[\u0640\u064B-\u0652]", "", text or "")
    for a, b in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        text = text.replace(a, b)
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.lower().split())


def _dedupe(text):
    """One point, once.

    The fold-up step repeats itself: the same heading comes back with a shorter
    tail, which is exactly what he saw in the first real run (the same bullet
    twice, one of them cut short). A summary that says a thing twice reads as a
    machine that was not paying attention, so identical lines go, and when a
    heading comes back the fullest line under it is the one that stays.
    """
    kept, seen = [], set()
    for line in (text or "").split("\n"):
        key = _norm(line)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        kept.append(line)
    best = {}
    for i, line in enumerate(kept):
        if ":" not in line:
            continue
        head = _norm(line.partition(":")[0])
        if head and (head not in best or len(_norm(line)) > len(_norm(kept[best[head]]))):
            best[head] = i
    out = []
    for i, line in enumerate(kept):
        head = _norm(line.partition(":")[0]) if ":" in line else ""
        if head and best.get(head) != i:
            continue
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _call(messages, cf, acc, max_tokens):
    """One call. Returns (text, neurons)."""
    body = json.dumps({"messages": messages, "max_tokens": max_tokens,
                       "temperature": 0.3}).encode()
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}",
        data=body, headers={"Authorization": f"Bearer {cf}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        data = json.loads(r.read().decode())
    result = data.get("result") or {}
    # Models on this account answer in two shapes: the chat shape
    # (choices[0].message.content) and the older one (response). Read both, and
    # never assume an empty string means the model had nothing to say.
    text = ""
    choices = result.get("choices") or []
    if choices:
        message = (choices[0] or {}).get("message") or {}
        text = message.get("content") or ""
    if not text:
        text = result.get("response") or result.get("text") or ""
    if isinstance(text, list):  # some chat models answer as message parts
        text = " ".join(str(p.get("text", p)) if isinstance(p, dict) else str(p) for p in text)
    usage = result.get("usage") or {}
    neurons = usage.get("neurons")
    if not neurons:
        neurons = (usage.get("prompt_tokens") or 0) * IN_RATE + \
                  (usage.get("completion_tokens") or 0) * OUT_RATE
    return _plain(_strip(text)), float(neurons or 0)


def _chunks(text, size=CHUNK):
    """Cut on sentence ends near the size, so a sentence is not split in two."""
    text = " ".join((text or "").split())
    out, start = [], 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind(". "), window.rfind("؟ "), window.rfind("! "), window.rfind("، "))
            if cut > size * 0.5:
                end = start + cut + 1
        out.append(text[start:end].strip())
        start = end
    return [c for c in out if c]


def transcript_text(data):
    return " ".join(seg.get("text", "") for seg in (data.get("segments") or [])).strip()


def summarize(data, cf, acc):
    """The whole lecture -> one summary. Returns what he reads, plus what it cost."""
    text = transcript_text(data)
    if not text:
        return {"text": "", "neurons": 0.0, "chunks": 0, "partial": False}
    parts = _chunks(text)
    summaries, neurons, done, partial = [], 0.0, 0, False
    for i, part in enumerate(parts):
        try:
            got, spent = _call([{"role": "system", "content": SYSTEM},
                                {"role": "user", "content": PART.format(i=i + 1, n=len(parts)) + "\n\n" + part}],
                               cf, acc, CHUNK_TOKENS)
        except Exception as e:
            # Whatever went wrong, the part's neurons are already spent and the
            # parts before it still read: keep them and mark the summary short
            # instead of throwing the whole answer away. The spend is returned
            # either way, so the allowance gate still sees it.
            why = _error_message(e) if isinstance(e, urllib.error.HTTPError) else type(e).__name__
            print("summary part", i + 1, "failed:", why, flush=True)
            partial = True
            break
        if got:
            summaries.append(got)
        neurons += spent
        done = i + 1
        print("summary part", i + 1, "of", len(parts), "kept", len(got), "chars", flush=True)

    if not summaries:
        return {"text": "", "neurons": neurons, "chunks": done, "partial": partial}
    if len(summaries) == 1:
        final = summaries[0]
    else:
        joined = "\n\n".join(f"[جزء {i + 1}]\n{s}" for i, s in enumerate(summaries))
        try:
            final, spent = _call([{"role": "system", "content": SYSTEM},
                                  {"role": "user", "content": MERGE + "\n\n" + joined}],
                                 cf, acc, MERGE_TOKENS)
            neurons += spent
        except Exception as e:
            why = _error_message(e) if isinstance(e, urllib.error.HTTPError) else type(e).__name__
            print("summary merge failed:", why, flush=True)
            # No fold-up: the parts still read, one after the other.
            final = "\n\n".join(summaries)
            partial = True
    final = final.strip()
    # The parts and the fold-up can both repeat a point; it goes before the
    # length is judged, so the answer he reads is one clean list.
    final = _dedupe(final)
    if len(final) > HARD_CHARS:
        try:
            shorter, spent = _call([{"role": "system", "content": SYSTEM},
                                    {"role": "user", "content": SHORTER + "\n\n" + final}],
                                   cf, acc, MERGE_TOKENS)
            neurons += spent
            if shorter:
                final = shorter
                print("summary shortened to", len(final), "chars", flush=True)
        except Exception as e:
            # Too long is a lesser problem than missing: keep what there is.
            print("summary shorten failed:", type(e).__name__, flush=True)
    return {"text": final, "neurons": round(neurons, 1), "chunks": done, "partial": partial}
