"""Stage 2: files from WhatsApp, sensitive files, slash commands and /convert."""
import io
import zipfile

import pytest
from PIL import Image

from app import convert, crypto, files, transport

pytestmark = pytest.mark.anyio
JID = "6281200000000@s.whatsapp.net"


def make_pdf(text: str) -> bytes:
    """Smallest PDF with one line of real text, built by hand so tests need no PDF writer."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for i, obj in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % o for o in offsets))
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref))
    return out.getvalue()


def make_png(width=3000, height=2000) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (200, 30, 30)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
async def wa(app_client, tmp_path, monkeypatch):
    """Client plus a gateway fake that also captures the bytes of every file it is asked to send."""
    http, gateway = app_client
    monkeypatch.setattr(files, "FILES_DIR", tmp_path)
    sent_files = []
    real = transport.gateway

    async def capturing(path, body=None):
        if path == "/send" and body.get("file_path"):
            sent_files.append((body, (tmp_path / body["file_path"]).read_bytes()))
        return await real(path, body)

    monkeypatch.setattr(transport, "gateway", capturing)
    token = (await http.post("/api/login", json={"password": "correct horse"})).json()["token"]
    http.headers["authorization"] = f"Bearer {token}"
    return http, gateway, sent_files, tmp_path


async def deliver(http, root, msg_id, text="", data=None, mime="application/pdf", filename="doc.pdf",
                  kind="document", **extra):
    body = {"wa_msg_id": msg_id, "jid": JID, "text": text, **extra}
    if data is not None:
        rel = f"inbox/{msg_id}.{filename.rsplit('.', 1)[-1]}"
        (root / "inbox").mkdir(exist_ok=True)
        (root / rel).write_bytes(data)
        body["media"] = {"kind": kind, "mime": mime, "filename": filename, "size": len(data), "path": rel}
    res = await http.post("/internal/webhook", headers={"x-gateway-token": "gw-token"}, json=body)
    assert res.status_code == 200, res.text
    await transport.drain()


def test_doc_period_from_caption():
    assert files.doc_period("slip gaji nov 2026") == "2026-11"
    assert files.doc_period("Tagihan Agustus 2026") == "2026-08"
    assert files.doc_period("rekening 2026-03") == "2026-03"
    assert files.doc_period("rekening 3/2026") == "2026-03"
    assert files.doc_period("no date here") is None
    assert files.doc_period("total 13/2026") is None


async def test_pdf_is_saved_indexed_and_acknowledged(wa):
    http, gateway, _, root = wa
    await deliver(http, root, "F1", data=make_pdf("Invoice total for November"), filename="invoice.pdf")
    row = (await files.search("november"))[0]
    assert row["filename"] == "invoice.pdf" and not row["sensitive"]
    assert "November" in row["snippet"]
    assert not (root / "inbox" / "F1.pdf").exists() and (root / row["path"]).exists()
    assert gateway.sent[0]["text"].startswith(f"Saved #{row['id']} invoice.pdf")
    content = (await http.get(f"/api/chats/{JID}")).json()["messages"][0]["content"]
    assert content == f"[file #{row['id']} invoice.pdf]"


async def test_images_are_shrunk_and_exif_free(wa):
    http, _, _, root = wa
    await deliver(http, root, "IMG", "struk bulan nov 2026", make_png(), "image/png", "photo.png", "image")
    row = (await files.search(""))[0]
    assert row["mime"] == "image/jpeg" and row["filename"] == "photo.jpg" and row["doc_period"] == "2026-11"
    with Image.open(root / row["path"]) as img:
        assert max(img.size) == files.MAX_IMAGE_SIDE and not img.getexif()


async def test_sensitive_files_are_encrypted_and_hidden_from_the_llm(wa):
    http, _, _, root = wa
    pdf = make_pdf("Account number 123456789")
    await deliver(http, root, "S1", "rekening bank #sensitive", pdf, filename="bank.pdf")
    row = (await files.search("bank"))[0]
    assert row["sensitive"] and row["path"].endswith(".enc")
    on_disk = (root / row["path"]).read_bytes()
    assert b"123456789" not in on_disk and crypto.decrypt_bytes(on_disk) == pdf
    assert await files.search("123456789") == []  # content never indexed
    assert "sensitive" in (await files.tool_ask_file(JID, row["id"], "what is the account number?"))["error"]
    assert (await files.tool_find_files(JID, "bank"))["files"][0]["snippet"] is None
    res = await http.get(f"/api/files/{row['id']}/download")
    assert res.status_code == 200 and res.content == pdf


async def test_convert_image_from_caption(wa):
    http, gateway, sent_files, root = wa
    await deliver(http, root, "C1", "/convert pdf", make_png(40, 30), "image/png", "scan.png", "image")
    body, data = sent_files[0]
    assert body["mime"] == "application/pdf" and body["filename"] == "scan.pdf" and data.startswith(b"%PDF")
    assert body["quoted_id"] == "C1"
    assert not (root / body["file_path"]).exists()  # temporary copy removed after sending


async def test_convert_pdf_by_replying_to_it(wa):
    http, gateway, sent_files, root = wa
    await deliver(http, root, "P1", data=make_pdf("Hello converter"), filename="letter.pdf")
    await deliver(http, root, "P2", "/convert docx", quoted_id="P1")
    body, data = sent_files[0]
    assert body["filename"] == "letter.docx"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert "word/document.xml" in z.namelist()
    assert "Hello converter" in files.extract_text(data, body["mime"], "letter.docx")


async def test_convert_errors_are_explained(wa, monkeypatch):
    http, gateway, _, root = wa
    monkeypatch.setattr(convert, "CONVERTER_URL", "http://127.0.0.1:9")
    await deliver(http, root, "E1", "/convert pdf")
    await deliver(http, root, "E2", data=make_pdf("x"), filename="a.pdf")
    await deliver(http, root, "E3", "/convert png", quoted_id="E2")
    await deliver(http, root, "E4", "/convert", quoted_id="E2")
    await deliver(http, root, "E5", "/convert pdf", b"PK fake docx", "application/msword", "report.docx")
    replies = [s["text"] for s in gateway.sent]
    assert replies[0].startswith("Reply to a file with /convert")
    assert replies[2] == "a.pdf can be converted to: docx, txt"
    assert "Options: docx, txt" in replies[3]
    assert "WAGENT_CONVERT=1" in replies[4]


async def test_help_reset_and_files_commands(wa, monkeypatch):
    http, gateway, _, root = wa
    await deliver(http, root, "H1", "/help")
    assert "/convert" in gateway.sent[0]["text"]
    await deliver(http, root, "H2", data=make_pdf("x"), filename="tax.pdf")
    await deliver(http, root, "H3", "/files tax")
    assert "tax.pdf" in gateway.sent[-1]["text"]
    await deliver(http, root, "H4", "/reset")
    from app import agent
    assert await agent.history(JID) == [{"role": "assistant", "content": gateway.sent[-1]["text"]}]
    await deliver(http, root, "H5", "/nope")
    assert "Unknown command /nope" in gateway.sent[-1]["text"]


async def test_rejected_media_gets_a_reason(wa):
    http, gateway, _, root = wa
    await deliver(http, root, "R1", media_error="too_large")
    await deliver(http, root, "R2", media_error="sticker_not_supported")
    assert [s["text"] for s in gateway.sent] == [transport.MEDIA_ERRORS["too_large"]]


async def test_media_path_must_stay_in_inbox(wa):
    http, _, _, _ = wa
    body = {"wa_msg_id": "X", "jid": JID, "media": {"kind": "document", "mime": "a", "size": 1, "path": "../etc/passwd"}}
    res = await http.post("/internal/webhook", headers={"x-gateway-token": "gw-token"}, json=body)
    assert res.status_code == 422


async def test_llm_send_file_tool_uses_the_current_chat(wa):
    http, _, sent_files, root = wa
    await deliver(http, root, "T1", data=make_pdf("x"), filename="cv.pdf")
    file_id = (await files.search("cv"))[0]["id"]
    with pytest.raises(ValueError, match=f"no file #{file_id}"):
        await files.tool_send_file(file_id, jid="6289999999999@s.whatsapp.net")
    assert (await files.tool_send_file(file_id, jid=JID))["sent"].startswith(f"#{file_id} cv.pdf")
    assert sent_files[0][0]["jid"] == JID


async def test_files_api_lists_and_deletes(wa):
    http, _, _, root = wa
    await deliver(http, root, "A1", data=make_pdf("quarterly report"), filename="q3.pdf")
    listed = (await http.get("/api/files", params={"q": "quarterly"})).json()["files"]
    assert [f["filename"] for f in listed] == ["q3.pdf"]
    path = root / listed[0]["path"]
    assert (await http.delete(f"/api/files/{listed[0]['id']}")).status_code == 200
    assert not path.exists() and (await http.get("/api/files")).json()["files"] == []
    assert (await http.delete(f"/api/files/{listed[0]['id']}")).status_code == 404
