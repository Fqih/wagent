"""Stage 0: webhook dedup, transport, admin auth, CORS, whitelist and pairing APIs."""
import asyncio
import time

import pytest

from app import auth, db, transport

pytestmark = pytest.mark.anyio
GW = {"x-gateway-token": "gw-token"}
MSG = {"wa_msg_id": "WA1", "jid": "6281200000001@s.whatsapp.net", "text": "halo", "quoted_id": None, "ts": 1}


async def login(client, password="correct horse"):
    res = await client.post("/api/login", json={"password": password})
    return res


async def headers(client):
    res = await login(client)
    return {"authorization": f"Bearer {res.json()['token']}"}


async def count(sql, *args):
    async with db.pool().acquire() as conn:
        return await conn.fetchval(sql, *args)


async def test_webhook_needs_gateway_token(app_client):
    client, _ = app_client
    assert (await client.post("/internal/webhook", json=MSG)).status_code == 401
    assert (await client.post("/internal/webhook", json=MSG, headers={"x-gateway-token": "nope"})).status_code == 401


async def test_duplicate_webhook_has_one_effect(app_client):
    client, gateway = app_client
    first = await client.post("/internal/webhook", json=MSG, headers=GW)
    second = await client.post("/internal/webhook", json=MSG, headers=GW)
    await transport.drain()
    assert first.json() == {"stored": True}
    assert second.json() == {"stored": False}
    assert await count("SELECT count(*) FROM messages WHERE role = 'user'") == 1
    assert len(gateway.sent) == 1


async def test_send_records_outbound_message_with_gateway_id(app_client):
    _, gateway = app_client
    msg_id = await transport.send(MSG["jid"], text="tes", quoted_id="WA1")
    assert msg_id == "BOT1"
    assert gateway.sent == [{"jid": MSG["jid"], "text": "tes", "quoted_id": "WA1"}]
    assert await count("SELECT count(*) FROM messages WHERE wa_msg_id = 'BOT1' AND role = 'assistant'") == 1


async def test_messages_from_one_chat_are_handled_in_order(app_client, monkeypatch):
    client, _ = app_client
    seen = []

    async def slow_handler(msg):
        seen.append(("start", msg["wa_msg_id"]))
        await asyncio.sleep(0.05 if msg["wa_msg_id"] == "A" else 0)
        seen.append(("end", msg["wa_msg_id"]))

    monkeypatch.setattr(transport, "handler", slow_handler)
    await client.post("/internal/webhook", json={**MSG, "wa_msg_id": "A"}, headers=GW)
    await client.post("/internal/webhook", json={**MSG, "wa_msg_id": "B"}, headers=GW)
    await transport.drain()
    assert seen == [("start", "A"), ("end", "A"), ("start", "B"), ("end", "B")]


async def test_admin_api_requires_valid_token(app_client):
    client, _ = app_client
    assert (await client.get("/api/whitelist")).status_code == 401
    assert (await login(client, "wrong")).status_code == 401
    assert (await client.get("/api/whitelist", headers=await headers(client))).status_code == 200
    expired = auth.make_token(ttl=-1)
    assert (await client.get("/api/whitelist", headers={"authorization": f"Bearer {expired}"})).status_code == 401
    good = auth.make_token()
    tampered = good[:-2] + ("AA" if not good.endswith("AA") else "BB")
    assert (await client.get("/api/whitelist", headers={"authorization": f"Bearer {tampered}"})).status_code == 401


async def test_login_is_rate_limited(app_client):
    client, _ = app_client
    auth.failures.clear()
    codes = [(await login(client, "wrong")).status_code for _ in range(6)]
    assert codes[:5] == [401] * 5
    assert codes[5] == 429
    auth.failures.clear()


async def test_password_can_be_changed(app_client):
    client, _ = app_client
    h = await headers(client)
    res = await client.put("/api/password", json={"current": "correct horse", "new": "a much longer pass"}, headers=h)
    assert res.status_code == 200
    assert (await login(client)).status_code == 401
    assert (await login(client, "a much longer pass")).status_code == 200


async def test_cors_allows_only_configured_origin(app_client):
    client, _ = app_client
    pre = {"access-control-request-method": "GET", "access-control-request-private-network": "true"}
    ok = await client.options("/api/whitelist", headers={"origin": "https://ui.example.com", **pre})
    bad = await client.options("/api/whitelist", headers={"origin": "https://evil.example.com", **pre})
    assert ok.headers.get("access-control-allow-origin") == "https://ui.example.com"
    assert ok.headers.get("access-control-allow-private-network") == "true"
    assert "access-control-allow-origin" not in bad.headers


async def test_whitelist_is_normalised_validated_and_pushed_to_gateway(app_client):
    client, gateway = app_client
    h = await headers(client)
    res = await client.put("/api/whitelist", json={"numbers": ["+62 812-0000-0001"]}, headers=h)
    assert res.json() == {"numbers": ["6281200000001"]}
    assert ("/whitelist/refresh", None) in gateway.calls
    assert (await client.put("/api/whitelist", json={"numbers": ["0812"]}, headers=h)).status_code == 422
    internal = await client.get("/internal/whitelist", headers=GW)
    assert internal.json() == {"numbers": ["6281200000001"]}


async def test_pairing_and_status_go_through_gateway(app_client):
    client, gateway = app_client
    h = await headers(client)
    assert (await client.get("/api/wa/status", headers=h)).json()["state"] == "open"
    assert (await client.post("/api/wa/pair", json={"phone": "+62 851-0000-0000"}, headers=h)).json() == {"code": "ABCD-EFGH"}
    assert ("/pair", {"phone": "6285100000000"}) in gateway.calls


async def test_token_lifetime(app_client):
    token = auth.make_token(ttl=60)
    assert auth.verify_token(token)
    assert not auth.verify_token(auth.make_token(ttl=-1))
    assert auth.token_expiry(token) > time.time()
