"""The only way in and out of WhatsApp: on_message() for inbound, send() for outbound.

Inbound messages are deduplicated by wa_msg_id (DB unique key) and handled one at a time per chat.
"""
import asyncio
import logging
import os
import time
import uuid
from pathlib import Path

import httpx

from app import agent, commands, db, files, finance, llm, media, pending, schedule  # noqa: F401 (tools register on import)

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
    content = f"{text or ''}\n[file {filename}]".strip() if file_path else text
    await db.pool().execute(
        "INSERT INTO messages (wa_msg_id, jid, role, content, latency_ms, error)"
        " VALUES ($1, $2, 'assistant', $3, $4, $5) ON CONFLICT (wa_msg_id) DO NOTHING",
        res["id"], jid, content, latency_ms, error)
    return res["id"]


async def send_bytes(jid: str, data: bytes, filename: str, mime: str, text: str | None = None,
                     quoted_id: str | None = None) -> str:
    """Send a generated or decrypted file; the copy for the gateway is deleted afterwards."""
    rel = f"out/{uuid.uuid4().hex}{Path(filename).suffix}"
    path = files.FILES_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    try:
        return await send(jid, text=text, file_path=rel, mime=mime, filename=filename, quoted_id=quoted_id)
    finally:
        path.unlink(missing_ok=True)


LLM_DOWN = "I could not reach the LLM right now. Check Assistant in the dashboard, then try again."
MEDIA_ERRORS = {
    "too_large": "That file is over 10 MB, so I did not save it.",
    "video_not_supported": "Videos are not supported. Send documents or photos.",
    "audio_not_supported": "Voice notes are turned off. Please type your message.",
    "download_failed": "I could not download that file. Please send it again.",
    "save_failed": "I could not save that file. Please send it again.",
}


async def handler(msg: dict) -> None:
    jid, msg_id, text = msg["jid"], msg["wa_msg_id"], (msg.get("text") or "").strip()
    if msg.get("media_error"):
        if reply := MEDIA_ERRORS.get(msg["media_error"]):  # stickers are ignored quietly
            await send(jid, text=reply, quoted_id=msg_id)
        return
    heard = None
    if (msg.get("media") or {}).get("kind") == "audio":
        if not (await media.settings())["voice"]:
            (files.FILES_DIR / msg["media"]["path"]).unlink(missing_ok=True)
            await send(jid, text=MEDIA_ERRORS["audio_not_supported"], quoted_id=msg_id)
            return
        try:
            heard = text = await media.transcribe(msg["media"])
        except media.MediaError as err:
            await send(jid, text=f"I could not understand that voice note: {err}", quoted_id=msg_id)
            return
        msg = {**msg, "media": None, "text": text}
        await db.pool().execute("UPDATE messages SET content = $2 WHERE wa_msg_id = $1", msg_id, f"[voice] {text}")
    file_row = None
    if msg.get("media"):
        try:
            file_row = await files.ingest(msg)
        except Exception:
            log.exception("saving file of %s failed", msg_id)
            await send(jid, text=MEDIA_ERRORS["save_failed"], quoted_id=msg_id)
            return
        await db.pool().execute("UPDATE messages SET content = $2 WHERE wa_msg_id = $1",
                                msg_id, f"{text}\n[file {files.label(file_row)}]".strip())
    if commands.is_command(text):
        out = await commands.run(msg, file_row)
        if "file" in out:
            await send_bytes(jid, *out["file"], text=out["text"], quoted_id=msg_id)
        else:
            await send(jid, text=out["text"], quoted_id=msg_id)
        return
    if not file_row and pending.is_answer(text):
        if (answer := await pending.answer(jid, text, msg.get("quoted_id"))) is not None:
            await send(jid, text=answer, quoted_id=msg_id)
            return
    if file_row and file_row["mime"].startswith("image/") and media.RECEIPT.search(text):
        if (await media.settings())["receipts"]:
            try:
                await media.propose_receipt(jid, file_row)
            except media.MediaError as err:
                await send(jid, text=f"Saved {files.label(file_row)}, but I could not read the receipt: {err}",
                           quoted_id=msg_id)
            return
    if file_row and not text:
        await send(jid, text=f"Saved {files.label(file_row)}. Ask me about it, or reply to it with /convert.",
                   quoted_id=msg_id)
        return
    started, error = time.monotonic(), None
    try:
        reply = await agent.reply(jid)
    except llm.LLMError as err:
        log.warning("llm failed for %s: %s", msg_id, err)
        reply, error = LLM_DOWN, str(err)[:500]
    if reply and heard:  # show what was heard, so a misheard amount is easy to spot
        reply = f"🎙 _{heard[:300]}_\n\n{reply}"
    if reply:
        await send(jid, text=reply, quoted_id=msg_id,
                   latency_ms=round((time.monotonic() - started) * 1000), error=error)


async def on_message(msg: dict) -> bool:
    """Store an inbound message; False if it was already seen (no second effect)."""
    new_id = await db.pool().fetchval(
        "INSERT INTO messages (wa_msg_id, jid, role, content) VALUES ($1, $2, 'user', $3) "
        "ON CONFLICT (wa_msg_id) DO NOTHING RETURNING id", msg["wa_msg_id"], msg["jid"],
        msg.get("text") or ("[attachment]" if msg.get("media") or msg.get("media_error") else ""))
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
