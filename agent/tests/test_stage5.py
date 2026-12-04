"""Morning summary: content from the database, sent at most once a day."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import db, finance, schedule, summary, transport
from tests.test_stage1b import JID, wa  # noqa: F401 (fixture)

pytestmark = pytest.mark.anyio
WIB = ZoneInfo("Asia/Jakarta")


async def seed():
    today = datetime.now(WIB).replace(hour=10, minute=0, second=0, microsecond=0)
    await schedule.create_event(JID, "Rapat sama Budi", today.strftime("%Y-%m-%dT%H:%M"))
    await schedule.create_event(JID, "Besok saja", (today + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M"))
    await db.pool().execute("INSERT INTO reminders (jid, text, due_at, repeat) VALUES ($1, 'minum obat', $2, 'daily')",
                            JID, today.replace(hour=20))
    await finance.add_transaction(JID, "out", 60000, "makan")
    await finance.add_transaction(JID, "in", 1000000, "gaji")
    await finance.set_budget(JID, "makan", 50000)


async def test_compose_uses_exact_numbers(wa):
    await seed()
    await db.set_setting("summary", {"enabled": True, "hour": 7, "language": "id"})
    text = await summary.compose()
    assert text.startswith("☀️ Selamat pagi!")
    assert "• 10:00 Rapat sama Budi" in text and "Besok saja" not in text
    assert "• 20:00 minum obat (berulang)" in text
    assert "Keluar Rp60.000 · masuk Rp1.000.000" in text and "Budget makan lewat Rp10.000" in text
    await db.set_setting("summary", {"enabled": True, "hour": 7, "language": "en"})
    assert "Spent Rp60.000 · income Rp1.000.000" in await summary.compose()


async def test_sent_once_per_day_and_retried_when_whatsapp_is_down(wa, monkeypatch):
    http, gateway, _ = wa
    await db.set_setting("whitelist", ["6281200000000"])
    hour = datetime.now(WIB).hour
    await db.set_setting("summary", {"enabled": True, "hour": hour, "language": "en"})
    real = transport.gateway

    async def down(path, body=None):
        raise transport.GatewayError(503, "whatsapp is not connected")

    monkeypatch.setattr(transport, "gateway", down)
    with pytest.raises(transport.GatewayError):
        await summary.tick()
    monkeypatch.setattr(transport, "gateway", real)
    assert await summary.tick() is True
    assert await summary.tick() is False
    assert len([s for s in gateway.sent if s["text"].startswith("☀️")]) == 1
    await db.set_setting("summary", {"enabled": True, "hour": (hour + 4) % 24, "language": "en"})
    await db.set_setting("summary_sent", "")
    assert await summary.tick() is False  # outside the hour window


async def test_summary_api(wa):
    http, gateway, _ = wa
    assert (await http.get("/api/assistant")).json()["summary"] == summary.DEFAULTS
    assert (await http.put("/api/assistant/summary", json={"enabled": True, "hour": 24, "language": "en"})).status_code == 422
    assert (await http.put("/api/assistant/summary", json={"enabled": True, "hour": 6, "language": "fr"})).status_code == 422
    assert (await http.put("/api/assistant/summary", json={"enabled": True, "hour": 6, "language": "id"})).status_code == 200
    assert "Selamat pagi" in (await http.post("/api/assistant/summary/preview")).json()["text"]
    assert (await http.post("/api/assistant/summary/send")).status_code == 400  # no owner number yet
    await db.set_setting("whitelist", ["6281200000000"])
    assert (await http.post("/api/assistant/summary/send")).status_code == 200
    assert gateway.sent[-1]["jid"] == "6281200000000@s.whatsapp.net"
