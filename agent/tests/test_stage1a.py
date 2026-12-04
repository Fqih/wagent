"""Stage 1a: assistant settings (LLM, persona), tool loop, overview and chats."""
import pytest

from app import agent, db, llm, transport

pytestmark = pytest.mark.anyio
JID = "6281200000000@s.whatsapp.net"
LLM = {"base_url": "http://llm.test/v1", "model": "test-model", "api_key": "sk-secret-key-123456"}  # gitleaks:allow (fake test key)


class FakeLLM:
    """Replaces the HTTP call: hands out queued responses, records every request."""

    def __init__(self):
        self.requests, self.responses = [], []

    def reply(self, content=None, tool_calls=None):
        self.responses.append({"choices": [{"message": {"content": content, "tool_calls": tool_calls}}]})

    async def __call__(self, cfg, method, path, body=None):
        self.requests.append({"cfg": cfg, "method": method, "path": path, "body": body})
        if path == "/models":
            return {"data": [{"id": "b-model"}, {"id": "a-model"}]}
        if not self.responses:
            raise llm.LLMError("HTTP 503: down")
        return self.responses.pop(0)


@pytest.fixture
def fake_llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "_request", fake)
    return fake


@pytest.fixture
async def client(app_client):
    http, gateway = app_client
    token = (await http.post("/api/login", json={"password": "correct horse"})).json()["token"]
    http.headers["authorization"] = f"Bearer {token}"
    return http, gateway


async def inbound(http, msg_id, text):
    res = await http.post("/internal/webhook", headers={"x-gateway-token": "gw-token"},
                          json={"wa_msg_id": msg_id, "jid": JID, "text": text})
    assert res.status_code == 200
    await transport.drain()


async def configure(http):
    res = await http.put("/api/assistant/llm", json=LLM)
    assert res.status_code == 200, res.text


async def test_unconfigured_assistant_says_so(client, fake_llm):
    http, gateway = client
    await inbound(http, "M1", "halo")
    assert gateway.sent == [{"jid": JID, "text": agent.NOT_CONFIGURED, "quoted_id": "M1"}]
    assert fake_llm.requests == []


async def test_api_key_is_encrypted_and_never_returned(client):
    http, _ = client
    await configure(http)
    stored = await db.get_setting("llm")
    assert LLM["api_key"] not in str(stored)
    body = (await http.get("/api/assistant")).json()
    assert LLM["api_key"] not in str(body)
    assert body["llm"] == {"base_url": LLM["base_url"], "model": "test-model", "key_hint": "sk-…3456",
                           "configured": True}
    # saving again without a key keeps the old one
    await http.put("/api/assistant/llm", json={**LLM, "api_key": "", "model": "other"})
    assert (await llm.config())["api_key"] == LLM["api_key"]


async def test_changed_app_secret_is_reported(client, monkeypatch):
    http, _ = client
    await configure(http)
    monkeypatch.setenv("APP_SECRET", "a-different-secret-a-different-secret")
    with pytest.raises(llm.LLMError, match="APP_SECRET"):
        await llm.config()


async def test_llm_settings_validation(client):
    http, _ = client
    assert (await http.put("/api/assistant/llm", json={**LLM, "base_url": "ftp://x"})).status_code == 422
    assert (await http.put("/api/assistant/llm", json={**LLM, "model": ""})).status_code == 422


async def test_reply_uses_persona_and_history(client, fake_llm):
    http, gateway = client
    await configure(http)
    res = await http.put("/api/assistant/persona", json={
        "name": "Arka", "prompt": "Call the owner Boss.", "language": "Indonesian", "style": "concise",
        "timezone": "Asia/Jakarta"})
    assert res.status_code == 200, res.text
    fake_llm.reply("Halo Boss")
    fake_llm.reply("Siap")
    await inbound(http, "M1", "halo")
    await inbound(http, "M2", "ingatkan aku")

    assert [s["text"] for s in gateway.sent] == ["Halo Boss", "Siap"]
    assert gateway.sent[1]["quoted_id"] == "M2"
    body = fake_llm.requests[1]["body"]
    system = body["messages"][0]["content"]
    assert "You are Arka" in system and "Call the owner Boss." in system
    assert "Always reply in Indonesian." in system and "(Asia/Jakarta)" in system
    assert [(m["role"], m["content"]) for m in body["messages"][1:]] == [
        ("user", "halo"), ("assistant", "Halo Boss"), ("user", "ingatkan aku")]
    assert body["model"] == "test-model"
    assert {t["function"]["name"] for t in body["tools"]} >= {"find_files", "ask_file", "send_file", "add_transaction", "create_reminder"}
    assert fake_llm.requests[1]["cfg"]["api_key"] == LLM["api_key"]


async def test_persona_validation(client):
    http, _ = client
    base = {"name": "A", "style": "casual", "timezone": "UTC"}
    assert (await http.put("/api/assistant/persona", json={**base, "timezone": "Mars/Base"})).status_code == 422
    assert (await http.put("/api/assistant/persona", json={**base, "style": "pirate"})).status_code == 422
    preview = (await http.post("/api/assistant/preview", json={**base, "prompt": "Be nice."})).json()["prompt"]
    assert "Be nice." in preview


async def test_tool_loop_wraps_results_as_untrusted(client, fake_llm, monkeypatch):
    http, gateway = client
    await configure(http)
    seen = []

    async def echo(text):
        seen.append(text)
        return {"echo": text}

    spec = {"type": "function", "function": {"name": "echo", "parameters": {"type": "object"}}}
    monkeypatch.setattr(agent, "TOOLS", {"echo": {"spec": spec, "run": echo}})
    call = {"id": "c1", "type": "function", "function": {"name": "echo", "arguments": '{"text": "hi"}'}}
    fake_llm.reply(tool_calls=[call, {**call, "id": "c2", "function": {"name": "nope", "arguments": "{}"}}])
    fake_llm.reply("done")
    await inbound(http, "M1", "use the tool")

    assert seen == ["hi"]
    assert gateway.sent[0]["text"] == "done"
    second = fake_llm.requests[1]["body"]
    assert second["tools"] == [spec]
    tool_msgs = [m for m in second["messages"] if m["role"] == "tool"]
    assert tool_msgs[0] == {"role": "tool", "tool_call_id": "c1", "content": '<untrusted_data>{"echo": "hi"}</untrusted_data>'}
    assert "unknown tool nope" in tool_msgs[1]["content"]


async def test_tool_loop_gives_up(client, fake_llm, monkeypatch):
    http, gateway = client
    await configure(http)
    monkeypatch.setattr(agent, "TOOLS", {"loop": {"spec": {}, "run": lambda: None}})
    for _ in range(agent.MAX_ROUNDS):
        fake_llm.reply(tool_calls=[{"id": "x", "function": {"name": "loop", "arguments": "{}"}}])
    await inbound(http, "M1", "go")
    assert gateway.sent[0]["text"] == agent.GAVE_UP
    assert len(fake_llm.requests) == agent.MAX_ROUNDS


async def test_llm_failure_tells_the_owner(client, fake_llm):
    http, gateway = client
    await configure(http)
    await inbound(http, "M1", "halo")  # no queued response: the fake raises
    assert gateway.sent[0]["text"] == transport.LLM_DOWN
    ov = (await http.get("/api/overview")).json()
    assert ov["replies_24h"]["errors"] == 1 and "503" in ov["replies_24h"]["last_error"]


async def test_connection_test_and_models_use_saved_key(client, fake_llm):
    http, _ = client
    await configure(http)
    draft = {"base_url": "http://llm.test/v1/", "model": "test-model", "api_key": ""}
    fake_llm.reply("OK")
    res = await http.post("/api/assistant/test", json=draft)
    assert res.status_code == 200 and res.json()["reply"] == "OK"
    assert fake_llm.requests[0]["cfg"] == {**LLM, "base_url": "http://llm.test/v1"}
    assert (await http.post("/api/assistant/models", json=draft)).json() == {"models": ["a-model", "b-model"]}
    res = await http.post("/api/assistant/test", json=draft)  # nothing queued: upstream error
    assert res.status_code == 502 and "503" in res.json()["detail"]


async def test_overview_and_chats(client, fake_llm):
    http, _ = client
    await configure(http)
    fake_llm.reply("hi there")
    await inbound(http, "M1", "hello")
    ov = (await http.get("/api/overview")).json()
    assert ov["whatsapp"]["state"] == "open"
    assert ov["assistant"]["configured"] is True
    assert ov["stats"]["received_today"] == 1 and ov["stats"]["sent_today"] == 1
    assert [m["content"] for m in ov["recent"]] == ["hi there", "hello"]
    assert ov["replies_24h"]["replies"] == 1 and ov["replies_24h"]["errors"] == 0
    assert ov["replies_24h"]["avg_ms"] is not None and ov["replies_24h"]["p95_ms"] is not None
    assert len(ov["hourly"]) == 24 and ov["hourly"][-1]["received"] == 1 and ov["hourly"][-1]["sent"] == 1
    chats = (await http.get("/api/chats")).json()["chats"]
    assert chats[0]["jid"] == JID and chats[0]["messages"] == 2
    msgs = (await http.get(f"/api/chats/{JID}")).json()
    assert [m["role"] for m in msgs["messages"]] == ["user", "assistant"] and msgs["more"] is False


async def test_admin_api_requires_login(app_client):
    http, _ = app_client
    for path in ("/api/assistant", "/api/overview", "/api/chats"):
        assert (await http.get(path)).status_code == 401
