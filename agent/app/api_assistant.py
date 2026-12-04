"""Admin API for the Assistant page: LLM connection and personality."""
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from app import agent, auth, crypto, db, llm, media, summary, transport

router = APIRouter(prefix="/api/assistant", dependencies=[Depends(auth.require_admin)])


class LLMSettings(BaseModel):
    base_url: str = Field(max_length=300)
    model: str = Field(default="", max_length=200)
    api_key: str = Field(default="", max_length=1000)  # empty = keep the saved key

    @field_validator("base_url")
    @classmethod
    def http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value.startswith(("http://", "https://")):
            raise ValueError("base URL must start with http:// or https://")
        return value


class Persona(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    prompt: str = Field(default="", max_length=4000)
    language: str = Field(default="auto", min_length=1, max_length=40)
    style: str = "casual"
    timezone: str = "UTC"

    @field_validator("style")
    @classmethod
    def known_style(cls, value: str) -> str:
        if value not in agent.STYLES:
            raise ValueError(f"style must be one of {', '.join(agent.STYLES)}")
        return value

    @field_validator("timezone")
    @classmethod
    def real_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as err:
            raise ValueError(f"unknown timezone {value}") from err
        return value


class MediaSettings(BaseModel):
    voice: bool
    voice_model: str = Field(default="whisper-1", min_length=1, max_length=200)
    voice_base_url: str = Field(default="", max_length=300)  # empty = the LLM connection above
    voice_api_key: str = Field(default="", max_length=1000)  # empty = keep the saved key
    receipts: bool
    vision_model: str = Field(default="", max_length=200)  # empty = the chat model

    @field_validator("voice_base_url")
    @classmethod
    def http_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith(("http://", "https://")):
            raise ValueError("base URL must start with http:// or https://")
        return value


class SummarySettings(BaseModel):
    enabled: bool
    hour: int = Field(ge=0, le=23)
    language: str = Field(pattern="^(en|id)$")


async def media_public() -> dict:
    s = await media.settings()
    enc = s.pop("voice_api_key_enc", "")
    try:
        hint = key_hint(crypto.decrypt(enc)) if enc else ""
    except ValueError:
        hint = ""
    return {**s, "voice_key_hint": hint}


def key_hint(key: str) -> str:
    return f"{key[:3]}…{key[-4:]}" if len(key) > 10 else ("set" if key else "")


async def draft_config(body: LLMSettings) -> dict:
    """Settings from the form, falling back to the saved key so it never has to be re-entered."""
    key = body.api_key
    if not key:
        saved = await db.get_setting("llm", {})
        try:
            key = crypto.decrypt(saved["api_key_enc"]) if saved.get("api_key_enc") else ""
        except ValueError:
            key = ""
    return {"base_url": body.base_url, "model": body.model, "api_key": key}


@router.get("")
async def get_assistant():
    saved = await db.get_setting("llm", {})
    try:
        key = crypto.decrypt(saved["api_key_enc"]) if saved.get("api_key_enc") else ""
    except ValueError:
        key = ""
    return {
        "llm": {"base_url": saved.get("base_url", ""), "model": saved.get("model", ""), "key_hint": key_hint(key),
                "configured": bool(saved.get("base_url") and saved.get("model"))},
        "persona": await agent.persona(),
        "styles": list(agent.STYLES),
        "media": await media_public(),
        "summary": await summary.settings(),
    }


@router.put("/summary")
async def put_summary(body: SummarySettings):
    await db.set_setting("summary", body.model_dump())
    return await get_assistant()


@router.post("/summary/preview")
async def preview_summary():
    return {"text": await summary.compose()}


@router.post("/summary/send")
async def send_summary():
    try:
        return {"text": await summary.send_now()}
    except ValueError as err:
        raise HTTPException(400, str(err)) from err
    except (transport.GatewayError, OSError) as err:
        raise HTTPException(502, f"could not send: {err}") from err


@router.put("/media")
async def put_media(body: MediaSettings):
    saved = await db.get_setting("media", {})
    values = body.model_dump(exclude={"voice_api_key"})
    if body.voice_base_url:
        values["voice_api_key_enc"] = (crypto.encrypt(body.voice_api_key) if body.voice_api_key
                                       else saved.get("voice_api_key_enc", ""))
    await db.set_setting("media", values)
    return await get_assistant()


@router.put("/llm")
async def put_llm(body: LLMSettings):
    if not body.model:
        raise HTTPException(422, "choose a model")
    saved = await db.get_setting("llm", {})
    key_enc = crypto.encrypt(body.api_key) if body.api_key else saved.get("api_key_enc", "")
    await db.set_setting("llm", {"base_url": body.base_url, "model": body.model, "api_key_enc": key_enc})
    return await get_assistant()


@router.post("/models")
async def list_models(body: LLMSettings):
    try:
        return {"models": await llm.models(await draft_config(body))}
    except llm.LLMError as err:
        raise HTTPException(502, str(err)) from err


@router.post("/test")
async def test_llm(body: LLMSettings):
    if not body.model:
        raise HTTPException(422, "choose a model")
    started = time.monotonic()
    try:
        msg = await llm.chat(await draft_config(body), [{"role": "user", "content": "Reply with the single word OK."}])
    except llm.LLMError as err:
        raise HTTPException(502, str(err)) from err
    return {"reply": (msg.get("content") or "").strip()[:200], "ms": round((time.monotonic() - started) * 1000)}


@router.put("/persona")
async def put_persona(body: Persona):
    await db.set_setting("persona", body.model_dump())
    return await get_assistant()


@router.post("/preview")
async def preview_prompt(body: Persona):
    """The exact system prompt the model will get, so the owner can see what a persona does."""
    p = body.model_dump()
    return {"prompt": agent.system_prompt(p, datetime.now(ZoneInfo(p["timezone"])))}
