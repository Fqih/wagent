import os

import pytest

os.environ.setdefault("APP_SECRET", "test-secret-test-secret-test-secret")
os.environ.setdefault("ADMIN_PASSWORD", "correct horse")
os.environ.setdefault("GATEWAY_TOKEN", "gw-token")
os.environ.setdefault("CORS_ORIGINS", "https://ui.example.com")

from app import db, main, transport  # noqa: E402


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeGateway:
    """Stands in for the WhatsApp gateway: records sends, hands out message ids."""

    def __init__(self):
        self.sent, self.calls, self.n = [], [], 0

    async def __call__(self, path, body=None):
        self.calls.append((path, body))
        if path == "/send":
            self.n += 1
            self.sent.append(body)
            return {"id": f"BOT{self.n}"}
        if path == "/status":
            return {"state": "open", "me": "6285100000000@s.whatsapp.net"}
        if path == "/pair":
            return {"code": "ABCD-EFGH"}
        return {}


@pytest.fixture
async def app_client(monkeypatch):
    import httpx

    gateway = FakeGateway()
    monkeypatch.setattr(transport, "gateway", gateway)
    async with main.app.router.lifespan_context(main.app):
        async with db.pool().acquire() as conn:
            await conn.execute("TRUNCATE messages, settings, files, events, reminders, transactions, budgets, pending_actions")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://agent")
        async with client:
            yield client, gateway
