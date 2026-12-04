"""Events and reminders: LLM tools and the reminder worker (polls every 30 s, sends each reminder once)."""
import asyncio
import calendar
import logging
from datetime import datetime, timedelta

import httpx

from app import agent, db, fmt, pending

log = logging.getLogger(__name__)
POLL_SECONDS = 30
MAX_ATTEMPTS = 5


def next_due(due: datetime, repeat: str, tz) -> datetime:
    """Next occurrence in the owner's local time (so 08:00 stays 08:00 across DST)."""
    local = due.astimezone(tz)
    if repeat == "daily":
        nxt = local + timedelta(days=1)
    elif repeat == "weekly":
        nxt = local + timedelta(weeks=1)
    else:  # monthly; the 31st becomes the last day of shorter months
        year, month = (local.year + local.month // 12, local.month % 12 + 1)
        nxt = local.replace(year=year, month=month, day=min(local.day, calendar.monthrange(year, month)[1]))
    return nxt.replace(tzinfo=tz) if nxt.tzinfo is None else nxt


# --- tools ---

async def create_event(jid: str, title: str, start_at: str, notes: str = "", remind_minutes_before: int | None = None):
    start = await fmt.parse_when(start_at)
    row = await db.pool().fetchrow(
        "INSERT INTO events (jid, title, start_at, notes) VALUES ($1, $2, $3, $4) RETURNING id",
        jid, title.strip(), start, notes)
    result = {"created_event": {"id": row["id"], "title": title, "start": await fmt.local(start)}}
    if remind_minutes_before is not None:
        due = start - timedelta(minutes=int(remind_minutes_before))
        rid = await db.pool().fetchval(
            "INSERT INTO reminders (jid, event_id, text, due_at) VALUES ($1, $2, $3, $4) RETURNING id",
            jid, row["id"], title.strip(), due)
        result["created_reminder"] = {"id": rid, "due": await fmt.local(due)}
    return result


async def list_events(jid: str, from_: str, to: str):
    rows = await db.pool().fetch(
        "SELECT id, title, start_at, notes FROM events WHERE jid = $1 AND status = 'active'"
        " AND start_at >= $2 AND start_at < $3 ORDER BY start_at LIMIT 50",
        jid, await fmt.parse_when(from_), await fmt.parse_when(to))
    return {"events": [{"id": r["id"], "title": r["title"], "start": await fmt.local(r["start_at"]), "notes": r["notes"]}
                       for r in rows]}


async def create_reminder(jid: str, text: str, due_at: str, repeat: str | None = None, event_id: int | None = None):
    due = await fmt.parse_when(due_at)
    if due < datetime.now(due.tzinfo) - timedelta(minutes=1):
        raise ValueError(f"{await fmt.local(due)} is in the past")
    if repeat not in (None, "daily", "weekly", "monthly"):
        raise ValueError("repeat must be daily, weekly or monthly")
    rid = await db.pool().fetchval(
        "INSERT INTO reminders (jid, event_id, text, due_at, repeat) VALUES ($1, $2, $3, $4, $5) RETURNING id",
        jid, event_id, text.strip(), due, repeat)
    return {"created_reminder": {"id": rid, "text": text, "due": await fmt.local(due), "repeat": repeat}}


async def list_reminders(jid: str):
    rows = await db.pool().fetch(
        "SELECT id, text, due_at, repeat FROM reminders WHERE jid = $1 AND status = 'pending' ORDER BY due_at LIMIT 50", jid)
    return {"reminders": [{"id": r["id"], "text": r["text"], "due": await fmt.local(r["due_at"]), "repeat": r["repeat"]}
                          for r in rows]}


async def _event(jid: str, event_id: int):
    row = await db.pool().fetchrow(
        "SELECT * FROM events WHERE id = $1 AND jid = $2 AND status = 'active'", int(event_id), jid)
    if not row:
        raise ValueError(f"no event #{event_id}")
    return row


async def delete_event(jid: str, event_id: int):
    row = await _event(jid, event_id)
    return await pending.request(jid, "delete_event", {"id": row["id"]},
                                 f"Delete event #{row['id']} {row['title']} ({await fmt.local(row['start_at'])})?")


async def update_event(jid: str, event_id: int, title: str | None = None, start_at: str | None = None,
                       notes: str | None = None):
    row = await _event(jid, event_id)
    changes = {k: v for k, v in {"title": title, "notes": notes}.items() if v is not None}
    if start_at:
        changes["start_at"] = (await fmt.parse_when(start_at)).isoformat()
    if not changes:
        raise ValueError("nothing to change")
    shown = ", ".join(f"{k} → {await fmt.local(datetime.fromisoformat(v)) if k == 'start_at' else v}"
                      for k, v in changes.items())
    return await pending.request(jid, "update_event", {"id": row["id"], **changes},
                                 f"Change event #{row['id']} {row['title']}: {shown}?")


async def delete_reminder(jid: str, reminder_id: int):
    row = await db.pool().fetchrow(
        "SELECT * FROM reminders WHERE id = $1 AND jid = $2 AND status = 'pending'", int(reminder_id), jid)
    if not row:
        raise ValueError(f"no pending reminder #{reminder_id}")
    return await pending.request(jid, "delete_reminder", {"id": row["id"]},
                                 f"Cancel reminder #{row['id']} \"{row['text']}\" ({await fmt.local(row['due_at'])})?")


# --- confirmed executors (run inside the confirmation transaction) ---

async def _do_delete_event(conn, p):
    await conn.execute("UPDATE events SET status = 'cancelled' WHERE id = $1", p["id"])
    await conn.execute("UPDATE reminders SET status = 'cancelled' WHERE event_id = $1 AND status = 'pending'", p["id"])
    return f"Event #{p['id']} deleted."


async def _do_update_event(conn, p):
    start = datetime.fromisoformat(p["start_at"]) if "start_at" in p else None
    await conn.execute(
        "UPDATE events SET title = coalesce($2, title), notes = coalesce($3, notes), start_at = coalesce($4, start_at)"
        " WHERE id = $1", p["id"], p.get("title"), p.get("notes"), start)
    return f"Event #{p['id']} updated."


async def _do_delete_reminder(conn, p):
    await conn.execute("UPDATE reminders SET status = 'cancelled' WHERE id = $1", p["id"])
    return f"Reminder #{p['id']} cancelled."


pending.register("delete_event", _do_delete_event)
pending.register("update_event", _do_update_event)
pending.register("delete_reminder", _do_delete_reminder)

ISO = {"type": "string", "description": "ISO 8601, e.g. 2026-12-05T09:00 (owner's local time)"}
agent.register_tool("create_event", "Add an event to the owner's calendar. Optionally add a reminder before it.",
                    {"title": {"type": "string"}, "start_at": ISO, "notes": {"type": "string"},
                     "remind_minutes_before": {"type": "integer"}},
                    create_event, required=["title", "start_at"], needs_jid=True)
agent.register_tool("list_events", "List events between two times.",
                    {"from": ISO, "to": ISO}, lambda jid, **a: list_events(jid, a["from"], a["to"]),
                    required=["from", "to"], needs_jid=True)
agent.register_tool("create_reminder", "Send the owner a WhatsApp reminder at a time, optionally repeating.",
                    {"text": {"type": "string"}, "due_at": ISO,
                     "repeat": {"type": "string", "enum": ["daily", "weekly", "monthly"]},
                     "event_id": {"type": "integer"}},
                    create_reminder, required=["text", "due_at"], needs_jid=True)
agent.register_tool("list_reminders", "List upcoming reminders.", {}, list_reminders, needs_jid=True)
agent.register_tool("delete_event", "Delete an event (the owner must confirm).",
                    {"event_id": {"type": "integer"}}, delete_event, required=["event_id"], needs_jid=True)
agent.register_tool("update_event", "Change an event's title, time or notes (the owner must confirm).",
                    {"event_id": {"type": "integer"}, "title": {"type": "string"}, "start_at": ISO,
                     "notes": {"type": "string"}}, update_event, required=["event_id"], needs_jid=True)
agent.register_tool("delete_reminder", "Cancel a pending reminder (the owner must confirm).",
                    {"reminder_id": {"type": "integer"}}, delete_reminder, required=["reminder_id"], needs_jid=True)


# --- worker ---

async def recover() -> None:
    """A reminder still 'sending' after a restart may or may not have gone out: never resend it."""
    await db.pool().execute(
        "UPDATE reminders SET status = 'ambiguous', last_error = 'agent restarted while sending'"
        " WHERE status = 'sending'")


async def tick() -> int:
    """Send every due reminder once. Returns how many were sent."""
    from app import transport

    rows = await db.pool().fetch(
        "UPDATE reminders SET status = 'sending', attempts = attempts + 1 WHERE id IN ("
        " SELECT id FROM reminders WHERE status = 'pending' AND due_at <= now()"
        " ORDER BY due_at FOR UPDATE SKIP LOCKED LIMIT 20) RETURNING *")
    sent = 0
    for r in rows:
        try:
            await transport.send(r["jid"], text=f"⏰ {r['text']}")
        except transport.GatewayError as err:
            if err.status == 503:  # WhatsApp not connected: nothing was sent, safe to retry later
                status = "pending" if r["attempts"] < MAX_ATTEMPTS else "failed"
            else:
                status = "ambiguous"
            await db.pool().execute("UPDATE reminders SET status = $2, last_error = $3 WHERE id = $1",
                                    r["id"], status, str(err)[:300])
            continue
        except httpx.ConnectError as err:  # gateway down: the request never left, retry next tick
            await db.pool().execute("UPDATE reminders SET status = $2, last_error = $3 WHERE id = $1", r["id"],
                                    "pending" if r["attempts"] < MAX_ATTEMPTS else "failed", f"gateway unreachable: {err}"[:300])
            continue
        except Exception as err:  # timeout or connection lost mid-request: it may have been delivered
            await db.pool().execute("UPDATE reminders SET status = 'ambiguous', last_error = $2 WHERE id = $1",
                                    r["id"], f"{err.__class__.__name__}: {err}"[:300])
            continue
        sent += 1
        async with db.pool().acquire() as conn, conn.transaction():
            await conn.execute("UPDATE reminders SET status = 'sent', sent_at = now() WHERE id = $1", r["id"])
            if r["repeat"]:
                await conn.execute(
                    "INSERT INTO reminders (jid, event_id, text, due_at, repeat) VALUES ($1, $2, $3, $4, $5)",
                    r["jid"], r["event_id"], r["text"], next_due(r["due_at"], r["repeat"], await fmt.tz()), r["repeat"])
    return sent


async def worker() -> None:
    await recover()
    while True:
        try:
            await tick()
        except Exception:
            log.exception("reminder tick failed")
        await asyncio.sleep(POLL_SECONDS)
