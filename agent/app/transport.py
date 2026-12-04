"""The only way in and out of WhatsApp: on_message() for inbound, send() for outbound.

Inbound messages are deduplicated by wa_msg_id (DB unique key) and handled one at a time per chat.
"""
import asyncio
import logging
import os
import time

import httpx

from app import agent, db, llm

log = logging.getLogger(__name__)
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://gateway:3000")
_locks: dict[str, asyncio.Lock] = {}
_tasks: set[asyncio.Task] = set()


class GatewayError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


async def _gateway(path: str, body: dict | None = None) -> dict:
    headers = {"x-gateway-token": os.environ["GATEWAY_TOKEN"]}
    async with httpx.AsyncClient(base_url=GATEWAY_URL, headers=headers, timeout=30) as client:
        res = await (client.get(path) if path == "/status" else client.post(path, json=body or {}))
    if res.status_code != 200:
        raise GatewayError(res.status_code, res.json().get("error", res.text))
    return res.json()


gateway = _gateway  # replaced by a fake in tests and scripts/mock_wa.py runs


async def send(jid: str, text: str | None = None, file_path: str | None = None, mime: str | None = None,
               filename: str | None = None, quoted_id: str | None = None,
               latency_ms: int | None = None, error: str | None = None) -> str:
    body = {"jid": jid, "text": text, "file_path": file_path, "mime": mime, "filename": filename,
            "quoted_id": quoted_id}
    res = await gateway("/send", {k: v for k, v in body.items() if v is not None})
    await db.pool().execute(
        "INSERT INTO messages (wa_msg_id, jid, role, content, latency_ms, error)"
        " VALUES ($1, $2, 'assistant', $3, $4, $5) ON CONFLICT (wa_msg_id) DO NOTHING", res["id"], jid, text or f"[file] {filename or file_path}", latency_ms, error)
    return res["id"]


LLM_DOWN = "I could not reach the LLM right now. Check Assistant in the dashboard, then try again."


async def handler(msg: dict) -> None:
    started, error = time.monotonic(), None
    try:
        text = await agent.reply(msg["jid"])
    except llm.LLMError as err:
        log.warning("llm failed for %s: %s", msg["wa_msg_id"], err)
        text, error = LLM_DOWN, str(err)[:500]
    if text:
        await send(msg["jid"], text=text, quoted_id=msg["wa_msg_id"],
                   latency_ms=round((time.monotonic() - started) * 1000), error=error)


async def on_message(msg: dict) -> bool:
    """Store an inbound message; False if it was already seen (no second effect)."""
    new_id = await db.pool().fetchval(
        "INSERT INTO messages (wa_msg_id, jid, role, content) VALUES ($1, $2, 'user', $3) "
        "ON CONFLICT (wa_msg_id) DO NOTHING RETURNING id", msg["wa_msg_id"], msg["jid"], msg.get("text") or "")
    if new_id is None:
        return False
    task = asyncio.create_task(_run(msg))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def _run(msg: dict) -> None:
    async with _locks.setdefault(msg["jid"], asyncio.Lock()):
        try:
            await handler(msg)
        except Exception:
            log.exception("handling %s failed", msg["wa_msg_id"])


async def drain() -> None:
    """Wait for queued handlers (tests, shutdown)."""
    while _tasks:
        await asyncio.gather(*list(_tasks), return_exceptions=True)


def reset() -> None:
    _locks.clear()
