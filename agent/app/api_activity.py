"""Admin API for the Overview and Chats pages (read-only)."""
from fastapi import APIRouter, Depends, Query

from app import agent, auth, db, transport

router = APIRouter(prefix="/api", dependencies=[Depends(auth.require_admin)])


@router.get("/overview")
async def overview():
    try:
        wa = await transport.gateway("/status")
    except (transport.GatewayError, OSError):
        wa = {"state": "unreachable"}
    p = await agent.persona()
    stats = await db.pool().fetchrow(
        "SELECT count(*) FILTER (WHERE role = 'user' AND created_at >= date_trunc('day', now() AT TIME ZONE $1)"
        " AT TIME ZONE $1) AS received_today,"
        " count(*) FILTER (WHERE role = 'assistant' AND created_at >= date_trunc('day', now() AT TIME ZONE $1)"
        " AT TIME ZONE $1) AS sent_today,"
        " count(*) AS total, max(created_at) FILTER (WHERE role = 'user') AS last_received FROM messages",
        p["timezone"])
    recent = await db.pool().fetch(
        "SELECT jid, role, content, created_at FROM messages ORDER BY created_at DESC, id DESC LIMIT 8")
    saved_llm = await db.get_setting("llm", {})
    return {
        "whatsapp": {"state": wa.get("state"), "me": wa.get("me")},
        "assistant": {"name": p["name"], "model": saved_llm.get("model", ""),
                      "configured": bool(saved_llm.get("base_url") and saved_llm.get("model"))},
        "allowed_numbers": len(await db.get_setting("whitelist", [])),
        "stats": dict(stats),
        "recent": [dict(r) for r in recent],
        "timezone": p["timezone"],
    }


@router.get("/chats")
async def chats():
    rows = await db.pool().fetch(
        "SELECT DISTINCT ON (jid) jid, content AS last_message, created_at AS last_at,"
        " count(*) OVER (PARTITION BY jid) AS messages FROM messages ORDER BY jid, created_at DESC, id DESC")
    return {"chats": sorted((dict(r) for r in rows), key=lambda r: r["last_at"], reverse=True)}


@router.get("/chats/{jid}")
async def chat_messages(jid: str, before: int | None = None, limit: int = Query(50, ge=1, le=200)):
    rows = await db.pool().fetch(
        "SELECT id, role, content, created_at FROM messages WHERE jid = $1 AND ($2::bigint IS NULL OR id < $2)"
        " ORDER BY id DESC LIMIT $3", jid, before, limit)
    return {"messages": [dict(r) for r in reversed(rows)], "more": len(rows) == limit}
