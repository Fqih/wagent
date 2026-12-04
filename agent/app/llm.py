"""OpenAI-compatible chat completions client (9Router, OpenRouter, Ollama, LiteLLM, ...).

Settings live in the DB (`llm` key): base_url, model and the API key encrypted with APP_SECRET.
"""
import httpx

from app import crypto, db

TIMEOUT = httpx.Timeout(90, connect=10)  # fail fast on a wrong host, wait for slow models


class LLMError(Exception):
    pass


async def config() -> dict | None:
    """Saved settings with the decrypted key, or None if the assistant is not configured."""
    saved = await db.get_setting("llm", {})
    if not saved.get("base_url") or not saved.get("model"):
        return None
    try:
        key = crypto.decrypt(saved["api_key_enc"]) if saved.get("api_key_enc") else ""
    except ValueError as err:
        raise LLMError(str(err)) from err
    return {"base_url": saved["base_url"], "model": saved["model"], "api_key": key}


async def _request(cfg: dict, method: str, path: str, body: dict | None = None) -> dict:
    headers = {"authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            res = await client.request(method, cfg["base_url"].rstrip("/") + path, json=body, headers=headers)
    except httpx.HTTPError as err:
        raise LLMError(f"cannot reach {cfg['base_url']}: {err.__class__.__name__}") from err
    if res.status_code != 200:
        raise LLMError(f"HTTP {res.status_code}: {res.text[:300]}")
    try:
        return res.json()
    except ValueError as err:
        raise LLMError("response is not JSON; is the base URL right (usually ends with /v1)?") from err


async def chat(cfg: dict, messages: list[dict], tools: list[dict] | None = None) -> dict:
    """One completion; returns the assistant message ({content, tool_calls?})."""
    body = {"model": cfg["model"], "messages": messages}
    if tools:
        body["tools"] = tools
    data = await _request(cfg, "POST", "/chat/completions", body)
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as err:
        raise LLMError(f"unexpected response: {str(data)[:300]}") from err


async def models(cfg: dict) -> list[str]:
    data = await _request(cfg, "GET", "/models")
    return sorted(m["id"] for m in data.get("data", []) if isinstance(m, dict) and "id" in m)
