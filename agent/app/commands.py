"""Slash commands, handled by code (no LLM call, no tokens): /help, /reset, /files, /convert."""
from datetime import datetime, timezone

from app import convert, db, files

HELP = """*Commands*
/help - this list
/reset - start a fresh conversation (the assistant forgets earlier messages)
/files [words] - your latest files, or search them
/convert <format> - reply to a file with it, or send a file with it as the caption
  images: pdf, png, jpg - PDF: docx, txt (text only) - Office files: pdf

*Just say it*
"makan siang 35rb" - records an expense ("gajian 8jt" for income)
"total pengeluaran bulan ini?" / "budget makan 1,5jt" / "sisa budget?"
"besok jam 10 rapat sama Budi" - adds an event
"ingetin minum obat tiap jam 8 malam" - reminders, once or repeating
"kirimin slip gaji bulan lalu" - finds and sends a saved file
Voice notes work too. A photo captioned "struk" becomes an expense draft.
Deleting anything asks first: reply *ya* to that message within 60 seconds.

Add #sensitive to a file caption to store it encrypted; its content never goes to the AI."""


def is_command(text: str) -> bool:
    return text.strip().startswith("/")


async def run(msg: dict, file_row: dict | None) -> dict:
    """Returns what to send: {"text": ...} and optionally {"file": (bytes, filename, mime)}."""
    name, _, arg = msg["text"].strip().partition(" ")
    name, arg = name.lower(), arg.strip()
    if name in ("/help", "/start"):
        return {"text": HELP}
    if name == "/reset":
        await db.set_setting(f"history_since:{msg['jid']}", datetime.now(timezone.utc).isoformat())
        return {"text": "Fresh start. I have forgotten our earlier messages."}
    if name == "/files":
        rows = await files.search(arg, limit=10, jid=msg["jid"])
        if not rows:
            return {"text": "No files found." if arg else "No files yet. Send me a document or photo."}
        return {"text": "\n".join(files.label(r) for r in rows)}
    if name == "/convert":
        return await _convert(msg, file_row, arg)
    return {"text": f"Unknown command {name}. Send /help for the list."}


async def _convert(msg: dict, file_row: dict | None, target: str) -> dict:
    row = file_row or (await files.by_message(msg["quoted_id"]) if msg.get("quoted_id") else None)
    if not row:
        return {"text": "Reply to a file with /convert pdf, or send a file with the caption /convert pdf."}
    if not target:
        options = ", ".join(convert.targets(row["filename"], row["mime"])) or "nothing"
        return {"text": f"Convert {row['filename']} to what? Options: {options}. Example: /convert pdf"}
    try:
        result = await convert.convert(files.read_bytes(row), row["filename"], row["mime"], target)
    except convert.ConvertError as err:
        return {"text": str(err)}
    return {"text": f"{row['filename']} → {result[1]}", "file": result}
