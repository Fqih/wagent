"""Admin API for the Schedule page. Changes made here need no WhatsApp confirmation: the
dashboard asks in-page, and only the signed-in admin can reach it."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import auth, db, fmt, schedule

router = APIRouter(prefix="/api/schedule", dependencies=[Depends(auth.require_admin)])


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    start_at: str = Field(max_length=40)
    notes: str = Field(default="", max_length=2000)
    remind_minutes_before: int | None = Field(default=None, ge=0, le=10080)


class ReminderIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    due_at: str = Field(max_length=40)
    repeat: str | None = Field(default=None, pattern="^(daily|weekly|monthly)$")


async def _jid() -> str:
    if jid := await db.owner_jid():
        return jid
    raise HTTPException(400, "allow your number under Access first")


async def _run(coro):
    try:
        return await coro
    except ValueError as err:
        raise HTTPException(422, str(err)) from err


@router.get("")
async def overview():
    events = await db.pool().fetch(
        "SELECT id, jid, title, start_at, notes FROM events WHERE status = 'active'"
        " AND start_at >= now() - interval '1 day' ORDER BY start_at LIMIT 100")
    reminders = await db.pool().fetch(
        "SELECT id, jid, event_id, text, due_at, repeat, status, attempts, sent_at, last_error FROM reminders"
        " WHERE status IN ('pending', 'sending') OR due_at >= now() - interval '7 days'"
        " ORDER BY status IN ('pending', 'sending') DESC, due_at LIMIT 200")
    return {"timezone": str(await fmt.tz()), "events": [dict(r) for r in events],
            "reminders": [dict(r) for r in reminders]}


@router.post("/events")
async def add_event(body: EventIn):
    return await _run(schedule.create_event(await _jid(), body.title, body.start_at, body.notes,
                                            body.remind_minutes_before))


@router.delete("/events/{event_id}")
async def delete_event(event_id: int):
    async with db.pool().acquire() as conn, conn.transaction():
        if not await conn.fetchval("SELECT 1 FROM events WHERE id = $1 AND status = 'active'", event_id):
            raise HTTPException(404, "event not found")
        return {"done": await schedule._do_delete_event(conn, {"id": event_id})}


@router.post("/reminders")
async def add_reminder(body: ReminderIn):
    return await _run(schedule.create_reminder(await _jid(), body.text, body.due_at, body.repeat))


@router.delete("/reminders/{reminder_id}")
async def cancel_reminder(reminder_id: int):
    if not await db.pool().fetchval(
            "UPDATE reminders SET status = 'cancelled' WHERE id = $1 AND status = 'pending' RETURNING id", reminder_id):
        raise HTTPException(404, "no pending reminder with that id")
    return {"cancelled": reminder_id}


@router.post("/reminders/{reminder_id}/resend")
async def resend(reminder_id: int):
    """Ambiguous or failed reminders are never resent automatically; the owner can decide here."""
    if not await db.pool().fetchval(
            "UPDATE reminders SET status = 'pending', due_at = now(), attempts = 0, last_error = NULL"
            " WHERE id = $1 AND status IN ('ambiguous', 'failed') RETURNING id", reminder_id):
        raise HTTPException(404, "only ambiguous or failed reminders can be resent")
    return {"queued": reminder_id}
