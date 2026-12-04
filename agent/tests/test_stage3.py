"""Stage 3: voice notes become text, receipt photos become confirmed expenses, streamed replies."""
import json

import pytest

from app import db, llm, media
from tests.test_stage1a import JID, configure, fake_llm  # noqa: F401 (fixture)
from tests.test_stage1b import call, reply_to, wa  # noqa: F401 (fixture)
from tests.test_stage2 import deliver, make_png

pytestmark = pytest.mark.anyio


@pytest.fixture
def heard(monkeypatch):
    """Fake speech-to-text: returns queued transcripts, records what it was sent."""
    calls, texts = [], []

    async def fake(cfg, model, data, filename, mime):
        calls.append({"model": model, "data": data, "filename": filename, "mime": mime})
        if not texts:
            raise llm.LLMError("HTTP 404: no such model")
        return texts.pop(0)

    monkeypatch.setattr(llm, "transcribe", fake)
    return calls, texts


async def voice(http, root, msg_id, data=b"OggS fake opus"):
    await deliver(http, root, msg_id, data=data, mime="audio/ogg; codecs=opus", filename="note.ogg", kind="audio")


async def test_voice_note_is_transcribed_and_answered(wa, fake_llm, heard):
    http, gateway, root = wa
    await configure(http)
    calls, texts = heard
    texts.append("makan siang tiga puluh lima ribu")
    fake_llm.reply(tool_calls=[call("add_transaction", type="out", amount_idr=35000, category="makan")])
    fake_llm.reply("Dicatat Rp35.000.")
    await voice(http, root, "V1")
    assert calls[0]["model"] == "whisper-1" and calls[0]["mime"] == "audio/ogg" and calls[0]["data"] == b"OggS fake opus"
    assert not list((root / "inbox").iterdir())  # audio never kept
    assert await db.pool().fetchval("SELECT content FROM messages WHERE wa_msg_id = 'V1'") == \
        "[voice] makan siang tiga puluh lima ribu"
    assert fake_llm.requests[0]["body"]["messages"][1]["content"] == "[voice] makan siang tiga puluh lima ribu"
    assert gateway.sent[-1]["text"] == "🎙 _makan siang tiga puluh lima ribu_\n\nDicatat Rp35.000."
    assert await db.pool().fetchval("SELECT amount_idr FROM transactions") == 35000


async def test_voice_yes_confirms_and_errors_are_reported(wa, heard):
    http, gateway, root = wa
    await configure(http)
    calls, texts = heard
    await voice(http, root, "V2")  # transcription fails
    assert gateway.sent[-1]["text"].startswith("I could not understand that voice note: HTTP 404")
    await db.set_setting("media", {"voice": False})
    await voice(http, root, "V3")
    assert gateway.sent[-1]["text"] == "Voice notes are turned off. Please type your message." and len(calls) == 1
    assert not list((root / "inbox").iterdir())


async def test_receipt_photo_drafts_expense_until_confirmed(wa, fake_llm):
    http, gateway, root = wa
    await configure(http)
    fake_llm.reply('```json\n{"merchant": "Indomaret", "total_idr": 45600, "date": "2026-12-03", "category": "Belanja"}\n```')
    await deliver(http, root, "R1", "struk", make_png(60, 80), "image/png", "struk.png", "image")
    vision = fake_llm.requests[0]["body"]
    assert "tools" not in vision and vision["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    confirm = gateway.sent[-1]["text"]
    assert "Indomaret" in confirm and "Rp45.600" in confirm and "03 Dec 2026" in confirm
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 0
    await reply_to(http, "R2", "ya", quoted_id=f"BOT{gateway.n}")
    row = await db.pool().fetchrow("SELECT * FROM transactions")
    assert (row["amount_idr"], row["category"], row["source"], row["note"]) == (45600, "belanja", "ocr", "Indomaret")
    assert row["file_id"] is not None


async def test_unreadable_receipt_keeps_the_file(wa, fake_llm):
    http, gateway, root = wa
    await configure(http)
    fake_llm.reply('{"error": "not a receipt"}')
    await deliver(http, root, "R3", "nota", make_png(60, 80), "image/png", "x.png", "image")
    assert "could not read the receipt: not a receipt" in gateway.sent[-1]["text"]
    assert await db.pool().fetchval("SELECT count(*) FROM files") == 1
    await db.set_setting("media", {"receipts": False})
    fake_llm.reply("Foto struk disimpan.")
    await deliver(http, root, "R4", "struk", make_png(60, 80), "image/png", "y.png", "image")
    assert gateway.sent[-1]["text"] == "Foto struk disimpan."  # plain chat when receipts are off


def test_streamed_reply_is_rebuilt():
    chunks = [
        {"choices": [{"delta": {"role": "assistant", "content": "Ha"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "add_", "arguments": '{"a"'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"name": "transaction", "arguments": ": 1}"}}]}}],
         "usage": {"prompt_tokens": 5}},
    ]
    text = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    out = llm.from_stream(text)
    msg = out["choices"][0]["message"]
    assert msg["content"] == "Halo" and out["usage"] == {"prompt_tokens": 5}
    assert msg["tool_calls"] == [{"id": "c1", "type": "function", "function": {"name": "add_transaction", "arguments": '{"a": 1}'}}]
    with pytest.raises(llm.LLMError):
        llm.from_stream("data: [DONE]\n")


async def test_media_settings_api(wa):
    http, _, _ = wa
    assert (await http.get("/api/assistant")).json()["media"] == {**media.DEFAULTS, "voice_key_hint": ""}
    res = await http.put("/api/assistant/media", json={"voice": True, "voice_model": "openai/whisper-1",
                                                       "receipts": False, "vision_model": ""})
    assert res.json()["media"]["voice_model"] == "openai/whisper-1"
    assert (await http.put("/api/assistant/media", json={"voice": True, "voice_model": "",
                                                         "receipts": True})).status_code == 422


async def test_separate_transcription_connection(wa, monkeypatch):
    http, gateway, root = wa
    body = {"voice": True, "voice_model": "whisper-large-v3-turbo", "voice_base_url": "https://stt.example/v1/",
            "voice_api_key": "gsk-test-key-0000000000", "receipts": True}  # gitleaks:allow (fake test key)
    shown = (await http.put("/api/assistant/media", json=body)).json()["media"]
    assert shown["voice_key_hint"] == "gsk…0000" and "voice_api_key_enc" not in shown
    assert "gsk-test" not in json.dumps(await db.get_setting("media"))  # stored encrypted
    await http.put("/api/assistant/media", json={**body, "voice_api_key": ""})  # keeps the key
    seen = []

    async def fake(cfg, model, data, filename, mime):
        seen.append((cfg, model))
        return "halo"

    monkeypatch.setattr(llm, "transcribe", fake)
    await deliver(http, root, "VS1", data=b"OggS", mime="audio/ogg", filename="n.ogg", kind="audio")
    assert seen == [({"base_url": "https://stt.example/v1", "api_key": "gsk-test-key-0000000000"},
                     "whisper-large-v3-turbo")]
    assert gateway.sent[-1]["text"].startswith("🎙 _halo_")  # no chat LLM configured: still transcribed
