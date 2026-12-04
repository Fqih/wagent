"""Stage 1b: confirmations, reminders, money, and file lookup by document month."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import db, files, finance, pending, schedule, transport
from tests.test_stage1a import JID, configure, fake_llm, inbound  # noqa: F401 (fixture)
from tests.test_stage2 import deliver, make_pdf

pytestmark = pytest.mark.anyio
WIB = ZoneInfo("Asia/Jakarta")


@pytest.fixture
async def wa(app_client, tmp_path, monkeypatch):
    http, gateway = app_client
    monkeypatch.setattr(files, "FILES_DIR", tmp_path)
    token = (await http.post("/api/login", json={"password": "correct horse"})).json()["token"]
    http.headers["authorization"] = f"Bearer {token}"
    await db.set_setting("persona", {"timezone": "Asia/Jakarta"})
    return http, gateway, tmp_path


def call(name, **args):
    return {"id": f"c-{name}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


async def reply_to(http, msg_id, text, quoted_id=None):
    res = await http.post("/internal/webhook", headers={"x-gateway-token": "gw-token"},
                          json={"wa_msg_id": msg_id, "jid": JID, "text": text, "quoted_id": quoted_id})
    assert res.status_code == 200
    await transport.drain()


async def expense(amount, category="makan", when=None, note=""):
    return (await finance.add_transaction(JID, "out", amount, category, note, when))["recorded"]["id"]


# --- money ---

def test_amount_parsing():
    assert finance.amount(25000) == 25000
    assert finance.amount("25.000") == 25000
    assert finance.amount("Rp1,500,000") == 1500000
    assert finance.amount(30000.0) == 30000
    for bad in (0, -5, 12.5, "25rb", True, None):
        with pytest.raises(ValueError):
            finance.amount(bad)


async def test_add_transaction_through_the_llm_echoes_formatted_value(wa, fake_llm):
    http, gateway, _ = wa
    await configure(http)
    fake_llm.reply(tool_calls=[call("add_transaction", type="out", amount_idr=25000, category="Makan", note="bakso")])
    fake_llm.reply("Dicatat: pengeluaran Rp25.000 makan (bakso).")
    await inbound(http, "F1", "bakso 25rb")
    row = await db.pool().fetchrow("SELECT * FROM transactions")
    assert (row["type"], row["amount_idr"], row["category"], row["source"]) == ("out", 25000, "makan", "manual")
    tool_msg = fake_llm.requests[1]["body"]["messages"][-1]["content"]
    assert '"amount": "Rp25.000"' in tool_msg and tool_msg.startswith("<untrusted_data>")


async def test_sums_match_sql_and_respect_local_month(wa):
    now = datetime.now(WIB)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    await expense(25000, "makan")
    await expense(17500, "makan")
    await expense(40000, "transport")
    await finance.add_transaction(JID, "in", 5_000_000, "gaji")
    # 00:30 WIB on the 1st is still the previous day in UTC; it belongs to this month
    await expense(1000, "makan", (month_start + timedelta(minutes=30)).isoformat())
    await expense(99999, "makan", (month_start - timedelta(minutes=1)).isoformat())  # last month
    result = await finance.sum_transactions(JID, group_by="category")
    by_cat = {g["category"]: g for g in result["groups"]}
    sql = await db.pool().fetchval(
        "SELECT sum(amount_idr) FROM transactions WHERE category = 'makan' AND occurred_at >= $1", month_start)
    assert sql == 43500 and by_cat["makan"]["expense"] == "Rp43.500"
    assert by_cat["transport"]["expense"] == "Rp40.000" and by_cat["gaji"]["income"] == "Rp5.000.000"
    total = (await finance.sum_transactions(JID))["groups"][0]
    assert (total["expense"], total["net"]) == ("Rp83.500", "Rp4.916.500")
    days = {g["day"]: g for g in (await finance.sum_transactions(JID, group_by="day"))["groups"]}
    assert days[month_start.date().isoformat()]["expense"] == "Rp1.000" or now.day == 1


async def test_budget_status(wa):
    await finance.set_budget(JID, "makan", 50000)
    await finance.set_budget(JID, "hiburan", 100000)
    await expense(30000)
    await expense(30000)
    status = {b["category"]: b for b in (await finance.budget_status(JID))["budgets"]}
    assert status["makan"]["over_by"] == "Rp10.000" and status["makan"]["used_percent"] == 120
    assert status["hiburan"]["spent"] == "Rp0" and status["hiburan"]["left"] == "Rp100.000"
    with pytest.raises(ValueError):
        await finance.budget_status(JID, "2026-13")


# --- confirmations ---

async def test_delete_needs_confirmation_and_duplicate_yes_has_one_effect(wa, fake_llm):
    http, gateway, _ = wa
    await configure(http)
    tid = await expense(25000, note="bakso")
    await expense(10000)
    fake_llm.reply(tool_calls=[call("delete_transaction", transaction_id=tid)])
    fake_llm.reply("Aku minta konfirmasi dulu ya.")
    await inbound(http, "D1", "hapus transaksi bakso")
    confirm = gateway.sent[0]
    assert "Rp25.000" in confirm["text"] and "ya" in confirm["text"]
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 2  # not deleted yet
    assert "Not done yet" in fake_llm.requests[1]["body"]["messages"][-1]["content"]

    await reply_to(http, "D2", "ya", quoted_id="BOT1")
    await reply_to(http, "D3", "ya", quoted_id="BOT1")
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 1
    assert [s["text"] for s in gateway.sent[2:]] == [f"Transaction #{tid} deleted.", "That action was already handled."]
    assert len(fake_llm.requests) == 2  # confirmations never go to the LLM


async def test_expired_confirmation_does_nothing(wa):
    http, gateway, _ = wa
    tid = await expense(25000)
    await finance.delete_transaction(JID, tid)
    await db.pool().execute("UPDATE pending_actions SET expires_at = now() - interval '1 second'")
    await reply_to(http, "E1", "ya", quoted_id="BOT1")
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 1
    assert gateway.sent[-1]["text"].startswith("That confirmation expired")


async def test_two_pending_without_quote_asks_again(wa):
    http, gateway, _ = wa
    a, b = await expense(1000), await expense(2000)
    await finance.delete_transaction(JID, a)
    await finance.delete_transaction(JID, b)
    await reply_to(http, "A1", "ya")
    assert "several actions" in gateway.sent[-1]["text"]
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 2
    await reply_to(http, "A2", "ya", quoted_id="BOT2")  # the second confirmation message
    assert await db.pool().fetchval("SELECT array_agg(id) FROM transactions") == [a]
    await reply_to(http, "A3", "batal")  # now exactly one is open: no quote needed
    assert gateway.sent[-1]["text"] == "Cancelled."
    assert await db.pool().fetchval("SELECT count(*) FROM transactions") == 1


async def test_yes_with_nothing_pending_goes_to_the_llm(wa, fake_llm):
    http, gateway, _ = wa
    await configure(http)
    fake_llm.reply("Ya apa nih?")
    await inbound(http, "Y1", "ya")
    assert gateway.sent[-1]["text"] == "Ya apa nih?"


async def test_concurrent_confirm_executes_once(wa):
    tid = await expense(1000)
    await finance.delete_transaction(JID, tid)
    import asyncio
    results = await asyncio.gather(*(pending.answer(JID, "ya", "BOT1") for _ in range(5)))
    assert results.count(f"Transaction #{tid} deleted.") == 1


# --- events and reminders ---

async def test_event_with_reminder_and_confirmed_delete(wa):
    http, gateway, _ = wa
    start = (datetime.now(WIB) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    created = await schedule.create_event(JID, "Rapat", start.strftime("%Y-%m-%dT%H:%M"), remind_minutes_before=30)
    assert created["created_event"]["start"].endswith("09:00") and created["created_reminder"]["due"].endswith("08:30")
    due = await db.pool().fetchval("SELECT due_at FROM reminders")
    assert due == start - timedelta(minutes=30)  # naive time was read as WIB
    listed = await schedule.list_events(JID, start.date().isoformat(), (start + timedelta(days=1)).date().isoformat())
    assert [e["title"] for e in listed["events"]] == ["Rapat"]
    await schedule.delete_event(JID, created["created_event"]["id"])
    await reply_to(http, "EV1", "iya", quoted_id="BOT1")
    assert await db.pool().fetchval("SELECT status FROM reminders") == "cancelled"
    assert (await schedule.list_events(JID, "2000-01-01", "2100-01-01"))["events"] == []


async def test_reminder_sent_once_and_repeats(wa):
    _, gateway, _ = wa
    await db.pool().execute(
        "INSERT INTO reminders (jid, text, due_at, repeat) VALUES ($1, 'minum obat', now() - interval '5 seconds', 'daily'),"
        " ($1, 'nanti', now() + interval '1 hour', NULL)", JID)
    assert await schedule.tick() == 1
    assert await schedule.tick() == 0
    assert [s["text"] for s in gateway.sent] == ["⏰ minum obat"]
    rows = await db.pool().fetch("SELECT status, due_at FROM reminders WHERE text = 'minum obat' ORDER BY id")
    assert [r["status"] for r in rows] == ["sent", "pending"]
    assert rows[1]["due_at"] - rows[0]["due_at"] == timedelta(days=1)


async def test_reminder_survives_restart_and_is_not_resent(wa):
    _, gateway, _ = wa
    await db.pool().execute(
        "INSERT INTO reminders (jid, text, due_at, status) VALUES ($1, 'was sending', now(), 'sending'),"
        " ($1, 'due later', now() + interval '2 seconds', 'pending')", JID)
    await schedule.recover()  # what the worker does on start
    assert await schedule.tick() == 0
    await db.pool().execute("UPDATE reminders SET due_at = now() - interval '1 second' WHERE text = 'due later'")
    assert await schedule.tick() == 1
    assert [s["text"] for s in gateway.sent] == ["⏰ due later"]
    assert await db.pool().fetchval("SELECT status FROM reminders WHERE text = 'was sending'") == "ambiguous"


async def test_send_timeout_is_ambiguous_and_whatsapp_down_retries(wa, monkeypatch):
    await db.pool().execute("INSERT INTO reminders (jid, text, due_at) VALUES ($1, 'x', now())", JID)

    async def timeout(path, body=None):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(transport, "gateway", timeout)
    await schedule.tick()
    assert await db.pool().fetchval("SELECT status FROM reminders") == "ambiguous"

    await db.pool().execute("TRUNCATE reminders")
    await db.pool().execute("INSERT INTO reminders (jid, text, due_at) VALUES ($1, 'y', now())", JID)

    async def not_open(path, body=None):
        raise transport.GatewayError(503, "whatsapp is not connected")

    monkeypatch.setattr(transport, "gateway", not_open)
    for _ in range(schedule.MAX_ATTEMPTS - 1):
        await schedule.tick()
        assert await db.pool().fetchval("SELECT status FROM reminders") == "pending"
    await schedule.tick()
    assert await db.pool().fetchval("SELECT (status, attempts)::text FROM reminders") == f"(failed,{schedule.MAX_ATTEMPTS})"


async def test_reminder_in_the_past_is_rejected(wa):
    with pytest.raises(ValueError, match="past"):
        await schedule.create_reminder(JID, "x", "2020-01-01T08:00")


def test_monthly_repeat_clamps_day():
    due = datetime(2027, 1, 31, 1, 0, tzinfo=timezone.utc)  # 08:00 WIB
    nxt = schedule.next_due(due, "monthly", WIB)
    assert (nxt.month, nxt.day, nxt.astimezone(WIB).hour) == (2, 28, 8)
    assert schedule.next_due(datetime(2026, 12, 15, tzinfo=WIB), "monthly", WIB).year == 2027


# --- files ---

async def test_payslip_last_month_found_by_doc_period_not_upload_date(wa):
    http, _, root = wa
    await deliver(http, root, "P1", "slip gaji okt 2026", make_pdf("Gaji Oktober"), filename="slip-okt.pdf")
    await deliver(http, root, "P2", "slip gaji nov 2026", make_pdf("Gaji November"), filename="slip-nov.pdf")
    await deliver(http, root, "P3", "slip gaji", make_pdf("Gaji tanpa bulan"), filename="slip.pdf")
    found = (await files.tool_find_files(JID, "slip gaji", doc_period="2026-11"))["files"]
    assert [f["filename"] for f in found] == ["slip-nov.pdf"]
    assert len((await files.tool_find_files(JID, "slip gaji"))["files"]) == 3


async def test_set_file_meta_alias_tags_and_sensitive(wa):
    http, gateway, root = wa
    await deliver(http, root, "M1", data=make_pdf("Nomor KTP 3171"), filename="scan.pdf")
    fid = (await files.search(""))[0]["id"]
    out = await files.tool_set_file_meta(JID, fid, alias="KTP", tags=["#identitas"], doc_period="2026-01")
    assert out["updated"]["alias"] == "KTP" and out["updated"]["tags"] == ["identitas"]
    assert [r["id"] for r in await files.search("KTP")] == [fid]
    assert [r["id"] for r in await files.search("identitas")] == [fid]
    await files.tool_set_file_meta(JID, fid, sensitive=True)
    row = await files.get(fid)
    assert row["sensitive"] and await files.search("3171") == []
    assert files.read_bytes(row) == make_pdf("Nomor KTP 3171")
    # making it readable again needs the owner's yes
    assert "confirmation" in (await files.tool_set_file_meta(JID, fid, sensitive=False))["status"]
    assert (await files.get(fid))["sensitive"]
    await reply_to(http, "M2", "ya", quoted_id=gateway.sent[-1] and f"BOT{gateway.n}")
    assert not (await files.get(fid))["sensitive"] and [r["id"] for r in await files.search("3171")] == [fid]


async def test_delete_file_confirmed(wa):
    http, gateway, root = wa
    await deliver(http, root, "R1", data=make_pdf("x"), filename="old.pdf")
    row = (await files.search("old"))[0]
    await files.tool_delete_file(JID, row["id"])
    assert (root / row["path"]).exists()
    await reply_to(http, "R2", "ya", quoted_id=f"BOT{gateway.n}")
    assert await files.get(row["id"]) is None and not (root / row["path"]).exists()


async def test_document_text_and_sensitive_content_never_reach_the_chat_llm(wa, fake_llm):
    http, gateway, root = wa
    await configure(http)
    await deliver(http, root, "K1", "rekening #rahasia", make_pdf("PIN 998877"), filename="bank.pdf")
    await deliver(http, root, "K2", "kontrak", make_pdf("Denda keterlambatan 5 persen"), filename="kontrak.pdf")
    bank, kontrak = sorted((await files.search(""))[:2], key=lambda r: r["id"])
    fake_llm.reply(tool_calls=[call("ask_file", file_id=bank["id"], question="PIN?"),
                               call("ask_file", file_id=kontrak["id"], question="berapa denda?")])
    fake_llm.reply("Dendanya 5 persen.")  # answer of the separate document call
    fake_llm.reply("Denda keterlambatan 5 persen, sesuai kontrak.")
    await inbound(http, "K3", "berapa denda di kontrak?")
    doc_call = next(r["body"] for r in fake_llm.requests if "tools" not in r["body"])
    assert "Denda keterlambatan" in doc_call["messages"][1]["content"]
    chat_calls = [r["body"] for r in fake_llm.requests if "tools" in r["body"]]
    for body in chat_calls:
        dumped = json.dumps(body)
        assert "998877" not in dumped and "Denda keterlambatan 5 persen\\n" not in dumped
        assert "<document" not in dumped
    assert gateway.sent[-1]["text"] == "Denda keterlambatan 5 persen, sesuai kontrak."
    assert "998877" not in json.dumps([r["body"] for r in fake_llm.requests])


# --- dashboard API ---

async def test_schedule_api(wa):
    http, gateway, _ = wa
    assert (await http.post("/api/schedule/reminders", json={"text": "x", "due_at": "2099-01-01T08:00"})).status_code == 400
    await db.set_setting("whitelist", ["6281200000000"])
    res = await http.post("/api/schedule/events", json={"title": "Dokter", "start_at": "2099-01-02T10:00",
                                                        "remind_minutes_before": 60})
    assert res.status_code == 200, res.text
    assert (await http.post("/api/schedule/reminders", json={"text": "x", "due_at": "2020-01-01T08:00"})).status_code == 422
    assert (await http.post("/api/schedule/reminders", json={"text": "y", "due_at": "2099-01-01T08:00",
                                                             "repeat": "yearly"})).status_code == 422
    body = (await http.get("/api/schedule")).json()
    assert [e["title"] for e in body["events"]] == ["Dokter"] and body["events"][0]["jid"] == JID
    assert body["reminders"][0]["status"] == "pending"
    rid = body["reminders"][0]["id"]
    await db.pool().execute("UPDATE reminders SET status = 'ambiguous' WHERE id = $1", rid)
    assert (await http.post(f"/api/schedule/reminders/{rid}/resend")).status_code == 200
    assert await schedule.tick() == 1 and gateway.sent[-1]["text"] == "⏰ Dokter"
    assert (await http.post(f"/api/schedule/reminders/{rid}/resend")).status_code == 404  # sent now
    assert (await http.delete(f"/api/schedule/events/{body['events'][0]['id']}")).status_code == 200
    assert (await http.get("/api/schedule")).json()["events"] == []


async def test_finance_api_and_csv(wa):
    http, _, _ = wa
    await db.set_setting("whitelist", ["6281200000000"])
    for t in ({"type": "out", "amount_idr": 25000, "category": "Makan", "note": "bakso, pedas"},
              {"type": "in", "amount_idr": 1000000, "category": "gaji"}):
        assert (await http.post("/api/finance/transactions", json=t)).status_code == 200
    assert (await http.post("/api/finance/transactions", json={"type": "out", "amount_idr": 1.5,
                                                                 "category": "x"})).status_code == 422
    assert (await http.put("/api/finance/budgets", json={"category": "makan", "limit_idr": 20000})).status_code == 200
    body = (await http.get("/api/finance")).json()
    assert body["total"] == {"income": 1000000, "expense": 25000, "count": 2}
    assert body["budgets"] == [{"category": "makan", "limit_idr": 20000, "spent": 25000}]
    assert [c["key"] for c in body["by_category"]][0] == "makan"
    assert (await http.get("/api/finance?period=2026-13")).status_code == 422
    csv_text = (await http.get(f"/api/finance/export.csv?period={body['period']}")).text
    assert csv_text.splitlines()[0] == "id,date,type,amount_idr,category,note,source"
    assert ',out,25000,makan,"bakso, pedas",manual' in csv_text
    tid = body["transactions"][0]["id"]
    assert (await http.delete(f"/api/finance/transactions/{tid}")).status_code == 200
    assert (await http.delete("/api/finance/budgets/makan")).status_code == 200
    assert (await http.get("/api/finance")).json()["total"]["count"] == 1


# --- benchmark scoring ---

async def test_benchmark_scores_tool_calls(wa, monkeypatch):
    from app import benchmark, llm

    async def fake(cfg, method, path, body=None):
        text = body["messages"][1]["content"]
        calls = None
        if text.startswith("makan siang"):
            calls = [call("add_transaction", type="out", amount_idr=35000, category="makan")]
        elif text.startswith("bensin"):
            calls = [call("add_transaction", type="out", amount_idr=15000, category="transport")]
        return {"choices": [{"message": {"content": "ok", "tool_calls": calls}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2}}

    monkeypatch.setattr(llm, "_request", fake)
    assert len(benchmark.CASES) == 30
    monkeypatch.setattr(benchmark, "CASES", benchmark.CASES[:2] + benchmark.CASES[-1:])
    s = await benchmark.bench({"base_url": "x", "model": "m", "api_key": ""})
    assert (s["correct"], s["amounts"], s["tokens_in"]) == (2, "1/2", 30)
    assert benchmark.check({"due_at": "2026-12-01T09:00|2027-01-01T09:00"}, {"due_at": "2027-01-01T09:00:00"}) == []
