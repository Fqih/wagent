"""Admin API for the Overview and Chats pages (read-only)."""
from fastapi import APIRouter, Depends, Query

from app import agent, auth, backup, db, transport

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
    replies = await db.pool().fetchrow(
        "SELECT count(*) AS replies, count(error) AS errors, round(avg(latency_ms)) AS avg_ms,"
        " percentile_disc(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,"
        " (array_agg(error ORDER BY created_at DESC) FILTER (WHERE error IS NOT NULL))[1] AS last_error"
        " FROM messages WHERE role = 'assistant' AND latency_ms IS NOT NULL"
        " AND created_at > now() - interval '24 hours'")
    hourly = await db.pool().fetch(
        "SELECT h AS hour, count(m.id) FILTER (WHERE m.role = 'user') AS received,"
        " count(m.id) FILTER (WHERE m.role = 'assistant') AS sent"
        " FROM generate_series(date_trunc('hour', now()) - interval '23 hours', date_trunc('hour', now()),"
        " interval '1 hour') AS h LEFT JOIN messages m ON date_trunc('hour', m.created_at) = h GROUP BY h ORDER BY h")
    saved_llm = await db.get_setting("llm", {})
    return {
        "replies_24h": {**dict(replies), "avg_ms": int(replies["avg_ms"]) if replies["avg_ms"] is not None else None},
        "hourly": [dict(r) for r in hourly],
        "whatsapp": {"state": wa.get("state"), "me": wa.get("me")},
        "assistant": {"name": p["name"], "model": saved_llm.get("model", ""),
                      "configured": bool(saved_llm.get("base_url") and saved_llm.get("model"))},
        "allowed_numbers": len(await db.get_setting("whitelist", [])),
        "stats": dict(stats),
        "recent": [dict(r) for r in recent],
        "timezone": p["timezone"],
        "last_backup": next(iter(backup.listing()), None),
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
