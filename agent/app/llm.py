"""OpenAI-compatible chat completions client (9Router, OpenRouter, Ollama, LiteLLM, ...).

Settings live in the DB (`llm` key): base_url, model and the API key encrypted with APP_SECRET.
"""
import json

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


async def _request(cfg: dict, method: str, path: str, body: dict | None = None, files: dict | None = None) -> dict:
    """JSON body, or multipart when `files` is given (then `body` holds the form fields)."""
    headers = {"authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    payload = {"data": body, "files": files} if files else {"json": body}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            res = await client.request(method, cfg["base_url"].rstrip("/") + path, headers=headers, **payload)
    except httpx.HTTPError as err:
        raise LLMError(f"cannot reach {cfg['base_url']}: {err.__class__.__name__}") from err
    if res.status_code != 200:
        raise LLMError(f"HTTP {res.status_code}: {res.text[:300]}")
    try:
        return res.json()
    except ValueError as err:
        if "data:" in res.text:  # some proxies stream even when asked not to
            return from_stream(res.text)
        raise LLMError("response is not JSON; is the base URL right (usually ends with /v1)?") from err


def from_stream(text: str) -> dict:
    """Rebuild a chat completion from server-sent event chunks."""
    content, calls, usage = [], {}, None
    for line in text.splitlines():
        if not line.startswith("data:") or line[5:].strip() in ("", "[DONE]"):
            continue
        try:
            chunk = json.loads(line[5:])
        except ValueError:
            continue
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or choice.get("message") or {}
            content.append(delta.get("content") or "")
            for call in delta.get("tool_calls") or []:
                slot = calls.setdefault(call.get("index", len(calls)),
                                        {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                slot["id"] = call.get("id") or slot["id"]
                fn = call.get("function") or {}
                slot["function"]["name"] += fn.get("name") or ""
                slot["function"]["arguments"] += fn.get("arguments") or ""
    if not content and not calls:
        raise LLMError(f"unexpected response: {text[:300]}")
    message = {"role": "assistant", "content": "".join(content) or None,
               "tool_calls": [calls[i] for i in sorted(calls)] or None}
    return {"choices": [{"message": message}], "usage": usage}


async def chat(cfg: dict, messages: list[dict], tools: list[dict] | None = None) -> dict:
    """One completion; returns the assistant message ({content, tool_calls?})."""
    body = {"model": cfg["model"], "messages": messages, "stream": False}
    if tools:
        body["tools"] = tools
    data = await _request(cfg, "POST", "/chat/completions", body)
    try:
        return data["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as err:
        raise LLMError(f"unexpected response: {str(data)[:300]}") from err


async def transcribe(cfg: dict, model: str, data: bytes, filename: str, mime: str) -> str:
    """Speech to text through the OpenAI-compatible /audio/transcriptions endpoint."""
    res = await _request(cfg, "POST", "/audio/transcriptions", {"model": model},
                         files={"file": (filename, data, mime)})
    if not isinstance(res.get("text"), str):
        raise LLMError(f"unexpected response: {str(res)[:300]}")
    return res["text"].strip()


async def models(cfg: dict) -> list[str]:
    data = await _request(cfg, "GET", "/models")
    return sorted(m["id"] for m in data.get("data", []) if isinstance(m, dict) and "id" in m)
