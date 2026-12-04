"""wagent agent: internal webhook for the gateway, admin JSON API for the web UI, static UI."""
import asyncio
import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app import (api_activity, api_assistant, api_files, api_finance, api_schedule, api_system, auth, backup, db,
                 schedule, summary, transport)

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
WEB_DIR = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web"))


def normalize_number(value: str) -> str:
    """Same rule as the gateway: digits only, international format with country code."""
    digits = re.sub(r"\D", "", value)
    if digits.startswith("0"):
        raise ValueError(f'"{value}": use the international format with a country code, e.g. 62812...')
    if not 8 <= len(digits) <= 15:
        raise ValueError(f'"{value}": invalid phone number')
    return digits


@asynccontextmanager
async def lifespan(_app: FastAPI):
    transport.reset()
    await db.connect()
    tasks = [asyncio.create_task(backup.scheduler()), asyncio.create_task(schedule.worker()),
             asyncio.create_task(summary.scheduler())]
    yield
    for task in tasks:
        task.cancel()
    await transport.drain()
    await db.close()


app = FastAPI(title="wagent", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in os.environ.get("CORS_ORIGINS", "").split(",") if o.strip()],
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["authorization", "content-type"],
    allow_private_network=True,  # UI on a public origin calling a tailnet (private) address
)
app.include_router(api_assistant.router)
app.include_router(api_activity.router)
app.include_router(api_files.router)
app.include_router(api_system.router)
app.include_router(api_schedule.router)
app.include_router(api_finance.router)
admin = [Depends(auth.require_admin)]
gateway_only = [Depends(auth.require_gateway)]


async def gateway_call(path: str, body: dict | None = None) -> dict:
    try:
        return await transport.gateway(path, body)
    except transport.GatewayError as err:
        raise HTTPException(502, f"gateway: {err}") from err
    except OSError as err:
        raise HTTPException(502, "gateway unreachable") from err


class Media(BaseModel):
    kind: str = Field(pattern="^(image|document|audio)$")
    mime: str = Field(max_length=200)
    filename: str | None = Field(default=None, max_length=255)
    size: int = Field(ge=0)
    path: str = Field(pattern=r"^inbox/[A-Za-z0-9_-]+\.[A-Za-z0-9]{1,8}$")


class Inbound(BaseModel):
    wa_msg_id: str = Field(min_length=1, max_length=200)
    jid: str = Field(min_length=3, max_length=200)
    text: str = Field(default="", max_length=20_000)
    quoted_id: str | None = None
    ts: int = 0
    media: Media | None = None
    media_error: str | None = Field(default=None, max_length=50)


class Login(BaseModel):
    password: str = Field(max_length=200)


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(min_length=10, max_length=200)


class Numbers(BaseModel):
    numbers: list[str] = Field(max_length=20)

    @field_validator("numbers")
    @classmethod
    def normalise(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(normalize_number(v) for v in values))


class Phone(BaseModel):
    phone: str

    @field_validator("phone")
    @classmethod
    def normalise(cls, value: str) -> str:
        return normalize_number(value)


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/internal/webhook", dependencies=gateway_only)
async def webhook(msg: Inbound):
    return {"stored": await transport.on_message(msg.model_dump())}


@app.get("/internal/whitelist", dependencies=gateway_only)
async def internal_whitelist():
    return {"numbers": await db.get_setting("whitelist", [])}


@app.post("/api/login")
async def login(body: Login, request: Request):
    token = await auth.login(body.password, request.client.host if request.client else "?")
    return {"token": token, "expires_at": auth.token_expiry(token)}


@app.put("/api/password", dependencies=admin)
async def change_password(body: PasswordChange):
    if not await auth.password_ok(body.current):
        raise HTTPException(401, "current password is wrong")
    await db.set_setting("admin_password_hash", auth.hash_password(body.new))
    return {"ok": True}


@app.get("/api/whitelist", dependencies=admin)
async def get_whitelist():
    return {"numbers": await db.get_setting("whitelist", [])}


@app.put("/api/whitelist", dependencies=admin)
async def put_whitelist(body: Numbers):
    await db.set_setting("whitelist", body.numbers)
    try:  # the gateway also reloads every minute, so a failure here only delays the change
        await transport.gateway("/whitelist/refresh")
    except (transport.GatewayError, OSError):
        logging.getLogger(__name__).warning("gateway whitelist refresh failed")
    return {"numbers": body.numbers}


@app.get("/api/wa/status", dependencies=admin)
async def wa_status():
    return await gateway_call("/status")


@app.post("/api/wa/pair", dependencies=admin)
async def wa_pair(body: Phone):
    return await gateway_call("/pair", {"phone": body.phone})


@app.post("/api/wa/logout", dependencies=admin)
async def wa_logout():
    return await gateway_call("/logout")


class WebFiles(StaticFiles):
    """UI files revalidate on every load (cheap ETag check), so an upgrade never runs stale JS."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["cache-control"] = "no-cache"
        return response


if WEB_DIR.is_dir():
    app.mount("/", WebFiles(directory=WEB_DIR, html=True), name="web")
