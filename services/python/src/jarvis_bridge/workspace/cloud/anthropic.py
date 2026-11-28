# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus src/llm_core.py: _convert_openai_content_to_anthropic, _build_anthropic_payload,
# _build_anthropic_headers, _anthropic_rejects_temperature and the "Anthropic streaming" branch of
# _stream_llm_inner, adapted to the ArjunOS InferenceProvider contract (ChatMessage in, ChatChunk out).
"""Anthropic Messages API adapter."""
from __future__ import annotations
import json, re
from typing import AsyncIterator
import httpx
from ...inference.base import Capabilities, ChatChunk, ChatMessage, ErrorKind, HealthStatus, ModelInfo, ProviderError
from ...inference.http import map_error, Timer
from ...security.netguard import NetPolicy, validate_endpoint, EndpointRejected

API_VERSION = "2023-06-01"


def rejects_temperature(model: str) -> bool:
    """Opus 4.7+ (and major-only ids such as claude-opus-5) reject the temperature field."""
    if not isinstance(model, str) or not model: return False
    m = re.search(r"(?<![a-z])opus[-_]?(\d{1,2})(?!\d)(?:[-_.](\d{1,2})(?!\d))?", model.lower())
    if not m: return False
    return (int(m.group(1)), int(m.group(2)) if m.group(2) else 0) >= (4, 7)


def _content(m: ChatMessage):
    if not m.images_b64: return m.content
    blocks = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b}} for b in m.images_b64]
    return blocks + [{"type": "text", "text": m.content or " "}]


def build_payload(model: str, messages: list[ChatMessage], *, temperature=None, max_tokens=None, tools=None, stream=True) -> dict:
    system, out = [], []
    for m in messages:
        if m.role == "system":
            system.append(m.content or "")
        elif m.role == "tool":
            out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": m.tool_call_id or "call_0", "content": m.content or ""}]})
        elif m.role == "assistant" and m.tool_calls:
            blocks = [{"type": "text", "text": m.content}] if m.content else []
            for i, c in enumerate(m.tool_calls):
                args = c.get("arguments")
                if isinstance(args, str):
                    try: args = json.loads(args)
                    except ValueError: args = {}
                blocks.append({"type": "tool_use", "id": c.get("id") or f"call_{i}", "name": c.get("name", ""), "input": args if isinstance(args, dict) else {}})
            out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": "assistant" if m.role == "assistant" else "user", "content": _content(m)})
    merged: list = []                                    # the API wants strictly alternating roles: merge neighbours
    for msg in out:
        if merged and merged[-1]["role"] == msg["role"]:
            a, b = merged[-1]["content"], msg["content"]
            as_blocks = lambda c: c if isinstance(c, list) else ([{"type": "text", "text": c}] if c else [])
            merged[-1] = {"role": msg["role"], "content": as_blocks(a) + as_blocks(b)}
        else: merged.append(msg)
    payload: dict = {"model": model, "messages": merged, "max_tokens": max_tokens if max_tokens and max_tokens > 0 else 4096}
    if temperature is not None and not rejects_temperature(model):
        payload["temperature"] = max(0.0, min(float(temperature), 1.0))      # Anthropic accepts 0..1 only
    if system:
        text = "\n\n".join(system); block = {"type": "text", "text": text}
        if tools or len(text) > 4000: block["cache_control"] = {"type": "ephemeral"}
        payload["system"] = [block]
    if stream: payload["stream"] = True
    if tools:
        conv = [{"name": t["function"]["name"], "description": t["function"].get("description", ""),
                 "input_schema": t["function"].get("parameters") or {"type": "object", "properties": {}}}
                for t in tools if isinstance(t, dict) and t.get("type") == "function" and isinstance(t.get("function"), dict)]
        if conv:
            conv[-1]["cache_control"] = {"type": "ephemeral"}
            payload["tools"] = conv
    return payload


class AnthropicProvider:
    version = "1"
    display_name = "Anthropic"
    local = False

    def __init__(self, base_url: str, *, provider_id: str, api_key: str, policy: NetPolicy, timeout: float = 300.0, transport=None):
        try: url = validate_endpoint(base_url, policy)
        except EndpointRejected as e: raise ProviderError(ErrorKind.REJECTED, str(e)) from e
        self.id, self.base_url = provider_id, url
        self._c = httpx.AsyncClient(base_url=url, follow_redirects=False, transport=transport,
                                    timeout=httpx.Timeout(timeout, connect=10.0),
                                    headers={"x-api-key": api_key, "anthropic-version": API_VERSION, "content-type": "application/json"})

    async def aclose(self): await self._c.aclose()

    async def list_models(self) -> list[ModelInfo]:
        try:
            r = await self._c.get("/models", params={"limit": 100}, timeout=15.0); r.raise_for_status(); j = r.json()
        except Exception as e: raise map_error(e) from e
        data = j.get("data") if isinstance(j, dict) else None
        if not isinstance(data, list): raise ProviderError(ErrorKind.PROTOCOL, "response is not a model list")
        return [ModelInfo(id=m["id"], provider_id=self.id, local=False, family="claude",
                          capabilities=Capabilities(chat=True, streaming=True, tools=True, vision=True))
                for m in data if isinstance(m, dict) and isinstance(m.get("id"), str)]

    async def health(self) -> HealthStatus:
        try:
            with Timer() as t: await self.list_models()
            return HealthStatus(True, t.ms)
        except Exception as e:
            pe = map_error(e); return HealthStatus(False, error=pe.as_dict(), detail=str(pe))

    async def model_capabilities(self, model: str) -> Capabilities:
        return Capabilities(chat=True, streaming=True, tools=True, vision=True)

    async def chat_stream(self, model: str, messages: list[ChatMessage], **opts) -> AsyncIterator[ChatChunk]:
        body = build_payload(model, messages, temperature=opts.get("temperature"), max_tokens=opts.get("max_tokens"),
                             tools=opts.get("tools") if isinstance(opts.get("tools"), list) else None)
        tool_blocks: dict = {}; usage_in = usage_out = None; stop = None
        try:
            async with self._c.stream("POST", "/messages", json=body) as r:
                if r.status_code >= 400:
                    raw = await r.aread(); detail = ""
                    try:
                        e = json.loads(raw).get("error"); detail = e.get("message", "") if isinstance(e, dict) else ""
                    except Exception: pass
                    kind = ErrorKind.AUTH if r.status_code in (401, 403) else ErrorKind.NOT_FOUND if r.status_code == 404 else ErrorKind.HTTP
                    raise ProviderError(kind, f"HTTP {r.status_code}" + (f": {detail[:300]}" if detail else ""), status=r.status_code)
                async for line in r.aiter_lines():
                    if not line.startswith("data:"): continue
                    data = line[5:].strip()
                    if not data.startswith("{"): continue
                    try: j = json.loads(data)
                    except ValueError: raise ProviderError(ErrorKind.PROTOCOL, "malformed SSE event")
                    evt = j.get("type", "")
                    if evt == "message_start":
                        u = (j.get("message") or {}).get("usage") or {}; usage_in = u.get("input_tokens")
                    elif evt == "content_block_start":
                        cb = j.get("content_block") or {}; idx = j.get("index", len(tool_blocks))
                        if cb.get("type") == "tool_use":
                            tool_blocks[idx] = {"id": cb.get("id") or f"call_{idx}", "name": cb.get("name") or "", "arguments": ""}
                        elif cb.get("type") in ("thinking", "redacted_thinking"):
                            yield ChatChunk(thinking=True)
                    elif evt == "content_block_delta":
                        d = j.get("delta") or {}; t = d.get("type")
                        if t == "text_delta" and d.get("text"): yield ChatChunk(delta=d["text"])
                        elif t == "thinking_delta": yield ChatChunk(thinking=True)
                        elif t == "input_json_delta":
                            idx = j.get("index")
                            if idx in tool_blocks: tool_blocks[idx]["arguments"] += d.get("partial_json") or ""
                    elif evt == "message_delta":
                        usage_out = (j.get("usage") or {}).get("output_tokens", usage_out)
                        stop = (j.get("delta") or {}).get("stop_reason") or stop
                    elif evt == "error":
                        e = j.get("error") or {}
                        raise ProviderError(ErrorKind.HTTP, "Anthropic error: " + str(e.get("message", "unknown"))[:300])
                    elif evt == "message_stop":
                        if tool_blocks: yield ChatChunk(tool_calls=[tool_blocks[i] for i in sorted(tool_blocks)])
                        fr = {"end_turn": "stop", "max_tokens": "length", "tool_use": "tool_calls"}.get(stop or "", stop)
                        yield ChatChunk(done=True, prompt_tokens=usage_in, completion_tokens=usage_out, finish_reason=fr)
                        return
                raise ProviderError(ErrorKind.PROTOCOL, "stream ended without message_stop")
        except ProviderError: raise
        except Exception as e: raise map_error(e) from e
