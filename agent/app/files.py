"""File store: files received on WhatsApp, kept under FILES_DIR/store and indexed in the `files` table.

Images are recompressed. Sensitive files (caption tag #sensitive, #private or #rahasia) are
encrypted on disk and their content is never extracted, so it never reaches the LLM or search.
"""
import io
import os
import re
import uuid
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageOps
from pypdf import PdfReader

from app import agent, crypto, db

FILES_DIR = Path(os.environ.get("FILES_DIR", "/data/files"))
SENSITIVE_TAGS = re.compile(r"#(sensitive|private|rahasia)\b", re.I)
MAX_TEXT = 200_000
MAX_IMAGE_SIDE = 2048
MONTHS = {m: i for i, names in enumerate([
    ("jan", "januari", "january"), ("feb", "februari", "february"), ("mar", "maret", "march"),
    ("apr", "april"), ("mei", "may"), ("jun", "juni", "june"), ("jul", "juli", "july"),
    ("agu", "agt", "aug", "agustus", "august"), ("sep", "sept", "september"),
    ("okt", "oct", "oktober", "october"), ("nov", "november"), ("des", "dec", "desember", "december"),
], start=1) for m in names}
COLUMNS = "id, wa_msg_id, jid, path, filename, mime, size, caption, doc_period, sensitive, created_at"


def doc_period(caption: str) -> str | None:
    """'slip gaji nov 2026' -> '2026-11'; also 2026-11, 11/2026, 11-2026."""
    text = caption.lower()
    if m := re.search(r"\b(20\d{2})[-/.](0?[1-9]|1[0-2])\b", text):
        return f"{m[1]}-{int(m[2]):02d}"
    if m := re.search(r"\b(0?[1-9]|1[0-2])[-/.](20\d{2})\b", text):
        return f"{m[2]}-{int(m[1]):02d}"
    if m := re.search(r"\b([a-z]{3,9})\.?\s+(20\d{2})\b", text):
        if m[1] in MONTHS:
            return f"{m[2]}-{MONTHS[m[1]]:02d}"
    return None


def extract_text(data: bytes, mime: str, filename: str) -> str:
    ext = Path(filename).suffix.lower()
    try:
        if mime == "application/pdf" or ext == ".pdf":
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        elif ext == ".docx":
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                root = ElementTree.fromstring(z.read("word/document.xml"))
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            text = "\n".join("".join(t.text or "" for t in p.iter(f"{ns}t")) for p in root.iter(f"{ns}p"))
        elif mime.startswith("text/") or ext in {".txt", ".md", ".csv"}:
            text = data.decode("utf-8", errors="replace")
        else:
            return ""
    except Exception:  # a broken or encrypted document is stored, just not searchable
        return ""
    return text[:MAX_TEXT].replace("\x00", "")


def compress_image(data: bytes) -> bytes:
    """Fit in 2048px, JPEG q82, EXIF (location!) dropped."""
    with Image.open(io.BytesIO(data)) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=82, optimize=True)
    return out.getvalue()


async def ingest(msg: dict) -> dict:
    """Move an inbox file into the store and index it. Returns the file row."""
    media, caption = msg["media"], msg.get("text") or ""
    inbox = FILES_DIR / media["path"]
    data = inbox.read_bytes()
    mime, filename = media["mime"], media.get("filename") or Path(media["path"]).name
    if media["kind"] == "image":
        data, mime = compress_image(data), "image/jpeg"
        filename = f"{Path(filename).stem}.jpg"
    sensitive = bool(SENSITIVE_TAGS.search(caption))
    content = "" if sensitive else extract_text(data, mime, filename)
    rel = f"store/{uuid.uuid4().hex}{'.enc' if sensitive else Path(filename).suffix.lower()}"
    (FILES_DIR / "store").mkdir(parents=True, exist_ok=True)
    (FILES_DIR / rel).write_bytes(crypto.encrypt_bytes(data) if sensitive else data)
    inbox.unlink(missing_ok=True)
    row = await db.pool().fetchrow(
        f"INSERT INTO files (wa_msg_id, jid, path, filename, mime, size, caption, doc_period, sensitive, content)"
        f" VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) RETURNING {COLUMNS}",
        msg["wa_msg_id"], msg["jid"], rel, filename, mime, len(data), caption, doc_period(caption), sensitive, content)
    return dict(row)


def read_bytes(row: dict) -> bytes:
    data = (FILES_DIR / row["path"]).read_bytes()
    return crypto.decrypt_bytes(data) if row["sensitive"] else data


async def get(file_id: int) -> dict | None:
    row = await db.pool().fetchrow(f"SELECT {COLUMNS} FROM files WHERE id = $1", file_id)
    return dict(row) if row else None


async def by_message(wa_msg_id: str) -> dict | None:
    row = await db.pool().fetchrow(f"SELECT {COLUMNS} FROM files WHERE wa_msg_id = $1", wa_msg_id)
    return dict(row) if row else None


async def search(query: str = "", limit: int = 20, jid: str | None = None) -> list[dict]:
    rows = await db.pool().fetch(
        f"SELECT {COLUMNS}, CASE WHEN sensitive OR $1 = '' THEN ''"
        " ELSE ts_headline('simple', content, websearch_to_tsquery('simple', $1), 'MaxWords=25, MinWords=8')"
        " END AS snippet FROM files"
        " WHERE ($1 = '' OR tsv @@ websearch_to_tsquery('simple', $1) OR filename ILIKE '%' || $1 || '%')"
        " AND ($3::text IS NULL OR jid = $3) ORDER BY created_at DESC LIMIT $2", query.strip(), limit, jid)
    return [dict(r) for r in rows]


async def delete(file_id: int) -> bool:
    path = await db.pool().fetchval("DELETE FROM files WHERE id = $1 RETURNING path", file_id)
    if path:
        (FILES_DIR / path).unlink(missing_ok=True)
    return path is not None


def label(row: dict) -> str:
    """How a file is shown to the owner and the LLM."""
    period = f", {row['doc_period']}" if row.get("doc_period") else ""
    return f"#{row['id']} {row['filename']}{period}{' (sensitive)' if row['sensitive'] else ''}"


# --- LLM tools. Sensitive files appear by name only; their content never leaves this module. ---

async def tool_search_files(query: str = "") -> dict:
    rows = await search(query, limit=10)
    return {"files": [{"id": r["id"], "filename": r["filename"], "period": r["doc_period"], "sensitive": r["sensitive"],
                       "received": r["created_at"].date().isoformat(), "snippet": r["snippet"]} for r in rows]}


async def tool_read_file(file_id: int) -> dict:
    row = await db.pool().fetchrow("SELECT id, filename, sensitive, content FROM files WHERE id = $1", int(file_id))
    if not row:
        return {"error": f"no file #{file_id}"}
    if row["sensitive"]:
        return {"error": "this file is marked sensitive; its content is not available to the assistant"}
    if not row["content"]:
        return {"error": "no readable text in this file (images and scanned PDFs are not read)"}
    return {"file": row["filename"], "text": row["content"][:20_000], "truncated": len(row["content"]) > 20_000}


async def tool_send_file(file_id: int, jid: str) -> dict:
    from app import transport  # transport imports this module

    row = await get(int(file_id))
    if not row or row["jid"] != jid:
        return {"error": f"no file #{file_id}"}
    await transport.send_bytes(jid, read_bytes(row), row["filename"], row["mime"])
    return {"sent": label(row)}


agent.register_tool("search_files", "Search the owner's saved files by words in the name, caption or text. "
                    "Empty query lists the latest files.",
                    {"query": {"type": "string"}}, tool_search_files)
agent.register_tool("read_file", "Read the text of a saved file (PDF, DOCX, TXT) to answer questions about it.",
                    {"file_id": {"type": "integer"}}, tool_read_file, required=["file_id"])
agent.register_tool("send_file", "Send a saved file back to the owner in this chat.",
                    {"file_id": {"type": "integer"}}, tool_send_file, required=["file_id"], needs_jid=True)
