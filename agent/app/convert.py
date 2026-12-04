"""File conversion for /convert. Images and PDF text are handled here; Office documents go to the
optional converter container (Gotenberg, LibreOffice inside), enabled with WAGENT_CONVERT=1."""
import io
import os
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
from PIL import Image

from app import files

CONVERTER_URL = os.environ.get("CONVERTER_URL", "http://converter:3000")
OFFICE = {".doc", ".docx", ".odt", ".rtf", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp", ".txt", ".md", ".csv"}
MIME = {
    "pdf": "application/pdf", "jpg": "image/jpeg", "png": "image/png", "txt": "text/plain",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class ConvertError(Exception):
    pass


def targets(filename: str, mime: str) -> list[str]:
    ext = Path(filename).suffix.lower()
    if mime.startswith("image/"):
        return ["pdf", "png", "jpg"]
    if ext == ".pdf":
        return ["docx", "txt"]
    if ext in {".txt", ".md", ".csv"}:
        return ["docx", "pdf"]
    if ext in OFFICE:
        return ["pdf"]
    return []


def text_docx(text: str) -> bytes:
    """A minimal valid .docx with one paragraph per line."""
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(line)}</w:t></w:r></w:p>' for line in text.splitlines())
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
           f"<w:body>{body}</w:body></w:document>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", doc)
    return out.getvalue()


async def office_to_pdf(data: bytes, filename: str) -> bytes:
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5)) as client:
            res = await client.post(f"{CONVERTER_URL}/forms/libreoffice/convert", files={"files": (filename, data)})
    except httpx.ConnectError as err:
        raise ConvertError("Office conversion is not enabled on this server. "
                           "Re-run the installer with WAGENT_CONVERT=1 to turn it on.") from err
    except httpx.HTTPError as err:
        raise ConvertError(f"converter failed: {err.__class__.__name__}") from err
    if res.status_code != 200:
        raise ConvertError(f"converter failed: HTTP {res.status_code} {res.text[:200]}")
    return res.content


async def convert(data: bytes, filename: str, mime: str, target: str) -> tuple[bytes, str, str]:
    """Returns (bytes, filename, mime) of the converted file."""
    target = target.lower().lstrip(".")
    target = {"jpeg": "jpg", "doc": "docx", "word": "docx", "text": "txt"}.get(target, target)
    allowed = targets(filename, mime)
    if target not in allowed:
        options = ", ".join(allowed) or "nothing"
        raise ConvertError(f"{filename} can be converted to: {options}")
    stem, ext = Path(filename).stem, Path(filename).suffix.lower()
    if mime.startswith("image/"):
        with Image.open(io.BytesIO(data)) as img:
            out = io.BytesIO()
            img.convert("RGB").save(out, {"jpg": "JPEG", "png": "PNG", "pdf": "PDF"}[target])
        result = out.getvalue()
    elif ext == ".pdf" or (ext in {".txt", ".md", ".csv"} and target == "docx"):
        text = files.extract_text(data, mime, filename)
        if not text.strip():
            raise ConvertError("no text found in this PDF (scanned pages need OCR, which is not supported)")
        result = text_docx(text) if target == "docx" else text.encode()
    else:
        result = await office_to_pdf(data, filename)
    return result, f"{stem}.{target}", MIME[target]
