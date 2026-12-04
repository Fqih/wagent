"""Confirmations for destructive tools. The model can only *request* an action: a pending_actions
row plus a confirmation message. Code executes it after the owner replies yes to that message.
Consuming the row and writing the data happen in one transaction, so a duplicate "yes" or an
expired one has no effect."""
import json
import re
from datetime import timedelta

from app import db

TTL = timedelta(seconds=60)
YES = re.compile(r"^(y|ya|iya|yes|ok|oke|okay|lanjut|gas|setuju|confirm)[.!\s]*$", re.I)
NO = re.compile(r"^(n|no|tidak|nggak|gak|ga|batal|cancel|jangan)[.!\s]*$", re.I)

# tool name -> async fn(conn, payload) -> str (done message). Registered by feature modules.
EXECUTORS: dict = {}


def register(tool: str, execute) -> None:
    EXECUTORS[tool] = execute


async def request(jid: str, tool: str, payload: dict, summary: str) -> dict:
    """Called from a tool: store the action and send the confirmation message."""
    from app import transport  # transport imports the modules that import this one

    row_id = await db.pool().fetchval(
        "INSERT INTO pending_actions (jid, tool, payload, summary, expires_at)"
        " VALUES ($1, $2, $3, $4, now() + $5::interval) RETURNING id", jid, tool, payload, summary, TTL)
    msg_id = await transport.send(jid, text=f"⚠️ {summary}\nReply *ya* to this message within 60 seconds to confirm.")
    await db.pool().execute("UPDATE pending_actions SET confirm_wa_msg_id = $2 WHERE id = $1", row_id, msg_id)
    return {"status": "waiting for the owner's confirmation", "summary": summary,
            "note": "Not done yet. Do not say it is done; the owner confirms by replying to the message."}


def is_answer(text: str) -> bool:
    return bool(YES.match(text.strip()) or NO.match(text.strip()))


async def answer(jid: str, text: str, quoted_id: str | None) -> str | None:
    """Handle a yes/no reply. Returns the reply text, or None if there is nothing to confirm."""
    await db.pool().execute(
        "UPDATE pending_actions SET status = 'expired' WHERE status = 'pending' AND expires_at <= now()")
    if quoted_id:
        row = await db.pool().fetchrow(
            "SELECT * FROM pending_actions WHERE jid = $1 AND confirm_wa_msg_id = $2", jid, quoted_id)
        if row is None:
            return None
    else:
        rows = await db.pool().fetch("SELECT * FROM pending_actions WHERE jid = $1 AND status = 'pending'", jid)
        if not rows:
            return None
        if len(rows) > 1:
            return "There are several actions waiting. Reply *ya* directly to the one you mean."
        row = rows[0]
    if row["status"] == "expired":
        return "That confirmation expired. Ask again if you still want it."
    if row["status"] != "pending":
        return "That action was already handled."
    confirmed = bool(YES.match(text.strip()))
    async with db.pool().acquire() as conn, conn.transaction():
        claimed = await conn.fetchval(
            "UPDATE pending_actions SET status = $2 WHERE id = $1 AND status = 'pending' AND expires_at > now()"
            " RETURNING id", row["id"], "done" if confirmed else "cancelled")
        if claimed is None:
            return "That confirmation expired. Ask again if you still want it."
        if not confirmed:
            return "Cancelled."
        payload = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"])
        return await EXECUTORS[row["tool"]](conn, payload)
