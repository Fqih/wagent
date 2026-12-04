"""Morning summary: today's agenda, reminders, and this month's money, sent once a day.

Written by code from the database, not by the LLM, so every number in it is exact.
"""
import asyncio
import logging
from datetime import date, datetime, timedelta

from app import db, finance, fmt

log = logging.getLogger(__name__)
DEFAULTS = {"enabled": False, "hour": 7, "language": "en"}
TEXT = {
    "en": {"hello": "☀️ Good morning! {day}", "agenda": "*Today*", "no_agenda": "Nothing on the calendar.",
           "reminders": "*Reminders today*", "money": "*{month} so far*", "spent": "Spent {out} · income {inc}",
           "yesterday": "Yesterday you spent {out}.", "over": "⚠️ {cat} budget is over by {amount}",
           "near": "{cat} budget {pct}% used", "repeat": "repeats"},
    "id": {"hello": "☀️ Selamat pagi! {day}", "agenda": "*Hari ini*", "no_agenda": "Tidak ada agenda.",
           "reminders": "*Pengingat hari ini*", "money": "*{month} sejauh ini*",
           "spent": "Keluar {out} · masuk {inc}", "yesterday": "Kemarin keluar {out}.",
           "over": "⚠️ Budget {cat} lewat {amount}", "near": "Budget {cat} terpakai {pct}%", "repeat": "berulang"},
}


async def settings() -> dict:
    return {**DEFAULTS, **await db.get_setting("summary", {})}


async def compose(today: date | None = None) -> str:
    tz = await fmt.tz()
    s = await settings()
    t = TEXT[s["language"]]
    today = today or datetime.now(tz).date()
    start = datetime.combine(today, datetime.min.time(), tz)
    end = start + timedelta(days=1)
    events = await db.pool().fetch(
        "SELECT title, start_at FROM events WHERE status = 'active' AND start_at >= $1 AND start_at < $2"
        " ORDER BY start_at", start, end)
    reminders = await db.pool().fetch(
        "SELECT text, due_at, repeat FROM reminders WHERE status = 'pending' AND event_id IS NULL"
        " AND due_at >= $1 AND due_at < $2 ORDER BY due_at", start, end)
    lines = [t["hello"].format(day=start.strftime("%a %d %b")), "", t["agenda"]]
    lines += [f"• {e['start_at'].astimezone(tz):%H:%M} {e['title']}" for e in events] or [t["no_agenda"]]
    if reminders:
        lines += ["", t["reminders"]]
        lines += [f"• {r['due_at'].astimezone(tz):%H:%M} {r['text']}{' (' + t['repeat'] + ')' if r['repeat'] else ''}"
                  for r in reminders]

    period, month_start, month_end = await finance.month_range(start.strftime("%Y-%m"))
    month = (await finance.totals(None, month_start, month_end) or [{"income": 0, "expense": 0}])[0]
    yesterday = (await finance.totals(None, start - timedelta(days=1), start) or [{"expense": 0}])[0]
    lines += ["", t["money"].format(month=start.strftime("%B")),
              t["spent"].format(out=fmt.idr(month["expense"]), inc=fmt.idr(month["income"]))]
    if yesterday["expense"]:
        lines.append(t["yesterday"].format(out=fmt.idr(yesterday["expense"])))
    _, budgets = await finance.budgets(None, period)
    for b in budgets:
        if b["spent"] > b["limit_idr"]:
            lines.append(t["over"].format(cat=b["category"], amount=fmt.idr(b["spent"] - b["limit_idr"])))
        elif b["spent"] * 100 >= b["limit_idr"] * 80:
            lines.append(t["near"].format(cat=b["category"], pct=b["spent"] * 100 // b["limit_idr"]))
    return "\n".join(lines)


async def send_now() -> str:
    from app import transport

    jid = await db.owner_jid()
    if not jid:
        raise ValueError("allow your number under Access first")
    text = await compose()
    await transport.send(jid, text=text)
    return text


async def tick() -> bool:
    """Send today's summary if it is due and not sent yet. The date is claimed before sending,
    so a crash mid-send skips the day instead of sending twice."""
    from app import transport

    s = await settings()
    now = datetime.now(await fmt.tz())
    late = not s["hour"] <= now.hour < s["hour"] + 3  # after a long outage, skip rather than send at night
    if not s["enabled"] or late or await db.get_setting("summary_sent") == now.date().isoformat():
        return False
    await db.set_setting("summary_sent", now.date().isoformat())
    try:
        await send_now()
    except transport.GatewayError as err:
        if err.status == 503:  # WhatsApp not connected: nothing went out, try again next minute
            await db.set_setting("summary_sent", "")
        raise
    return True


async def scheduler() -> None:
    while True:
        await asyncio.sleep(60)
        try:
            await tick()
        except Exception:
            log.exception("morning summary failed")
