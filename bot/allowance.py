"""What the free allowance has cost, and when there is room again.

Cloudflare gives 10,000 neurons per rolling day, not per calendar day. Its usage
dashboard buckets by UTC date, so it reads zero just after midnight while the
real counter still holds yesterday's spend; on 9 December it summed to 11,072
used at a moment when a live one-second call answered "you have used up your
daily free allocation". That dashboard can only ever say "no room right now".

A run that finishes knows exactly what it spent, because the API returns the
number. So each run writes that number down with the time it spent it. That
record answers the question the dashboard cannot: will the lecture he just sent
finish before the allowance runs out, and if it will not, at what clock time does
the room come back.

Only counts and times are written here. Not one word of a lecture.
"""
import json
import os
from datetime import datetime, timedelta, timezone

NEURONS_PER_DAY = 10000
WINDOW = timedelta(hours=24)
KEEP = timedelta(hours=48)   # a day of window plus slack for clock skew


def path():
    """Where the log lives. The job checks the repository out, so the file that
    travels between runs is the one in state/."""
    explicit = os.environ.get("ALLOWANCE_LOG", "").strip()
    if explicit:
        return explicit
    root = os.environ.get("GITHUB_WORKSPACE") or os.getcwd()
    return os.path.join(root, "state", "allowance.json")


def _at(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value or "").strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def load(p=None):
    """Every recorded spend, oldest first. A missing or damaged file is an empty
    log: a bot that has never run has spent nothing it knows of."""
    try:
        with open(p or path(), encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return []
    raw = data.get("entries") if isinstance(data, dict) else data
    entries = []
    for item in raw or []:
        when = _at((item or {}).get("at"))
        try:
            neurons = float((item or {}).get("neurons") or 0)
        except (TypeError, ValueError):
            continue
        if when and neurons > 0:
            entries.append({"at": when, "neurons": neurons,
                            "minutes": item.get("minutes") or 0,
                            "note": item.get("note") or ""})
    entries.sort(key=lambda e: e["at"])
    return entries


def save(entries, p=None):
    """Write the log back, keeping only what can still be counting."""
    now = datetime.now(timezone.utc)
    live = [e for e in entries if e["at"] > now - KEEP]
    live.sort(key=lambda e: e["at"])
    target = p or path()
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    body = {"note": ("What each lecture run spent, in neurons, and when. Written by the bot, "
                     "read by the gate that decides whether the next lecture fits in the free "
                     "allowance. Counts and times only."),
            "entries": [{"at": e["at"].astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "neurons": round(e["neurons"], 1),
                         "minutes": round(float(e.get("minutes") or 0), 1),
                         "note": e.get("note") or ""} for e in live]}
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, target)
    return body


def record(neurons, minutes=0, note="", p=None):
    """One run's spend, written down where the next run will read it."""
    try:
        neurons = float(neurons or 0)
    except (TypeError, ValueError):
        neurons = 0.0
    if neurons <= 0:
        return None
    entries = load(p)
    entry = {"at": datetime.now(timezone.utc), "neurons": neurons,
             "minutes": minutes, "note": note}
    entries.append(entry)
    save(entries, p)
    return entry


def spent(entries, now=None):
    """Neurons spent inside the rolling day that is still counting."""
    now = now or datetime.now(timezone.utc)
    return sum(e["neurons"] for e in entries if e["at"] > now - WINDOW)


def left_now(entries, dashboard_left=None, now=None):
    """How much of the free allowance is free right now, or None when nothing
    knows.

    The measured log wins whenever it holds anything: the dashboard sums whole
    UTC dates, so it keeps saying "nothing left" for hours after the real
    counter has started to come back. The dashboard is only a fallback for a bot
    that has not measured anything yet.
    """
    now = now or datetime.now(timezone.utc)
    if any(e["at"] > now - WINDOW for e in entries):
        return max(0.0, NEURONS_PER_DAY - spent(entries, now))
    return None if dashboard_left is None else max(0.0, float(dashboard_left))


def room_at(entries, need, now=None):
    """The first moment this much would fit, or None if it never would.

    Spend ages out one entry at a time, oldest first, so the answer is the moment
    the oldest entries that have to go are a day old. None means the lecture is
    bigger than a whole day's allowance, and no amount of waiting helps.
    """
    now = now or datetime.now(timezone.utc)
    need = float(need)
    if need > NEURONS_PER_DAY:
        return None
    live = sorted((e for e in entries if e["at"] > now - WINDOW), key=lambda e: e["at"])
    remaining = sum(e["neurons"] for e in live)
    if NEURONS_PER_DAY - remaining >= need:
        return now
    for entry in live:
        remaining -= entry["neurons"]
        if NEURONS_PER_DAY - remaining >= need:
            when = entry["at"] + WINDOW
            return when if when > now else now
    return now


def fits(entries, need, now=None):
    """(True, None) when the lecture can finish, otherwise (False, when it can)."""
    now = now or datetime.now(timezone.utc)
    when = room_at(entries, need, now)
    if when is not None and when <= now:
        return True, None
    return False, when


_DIGITS = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


def clock_ar(moment, timezone_name="Africa/Cairo"):
    """The clock time as he says it: '٧:١٥ بالليل'."""
    try:
        from zoneinfo import ZoneInfo
        local = moment.astimezone(ZoneInfo(timezone_name))
    except Exception:
        local = moment.astimezone(timezone(timedelta(hours=2)))
    hour, minute = local.hour, local.minute
    if hour < 5:
        part = "بالليل"
    elif hour < 12:
        part = "الصبح"
    elif hour < 17:
        part = "بعد الضهر"
    else:
        part = "بالليل"
    twelve = hour % 12 or 12
    text = f"{twelve}" if minute == 0 else f"{twelve}:{minute:02d}"
    return f"{text.translate(_DIGITS)} {part}"
