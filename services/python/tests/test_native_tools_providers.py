"""Native function calling at the provider layer, against local HTTP stand-ins that speak each engine's real wire format (Ollama /api/chat NDJSON, OpenAI-style SSE).
What is proved: the request carries the tool definitions and tool messages in the engine's format, and every shape of tool call in the reply is read into one structure.
What is not: that any particular model's own chat template produces calls (that needs the model)."""
import json
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from mockservers import serve
from jarvis_bridge.inference.base import ChatMessage, ErrorKind, ProviderError
from jarvis_bridge.inference.ollama import OllamaProvider
from jarvis_bridge.inference.openai_compat import OpenAICompatProvider

TOOLS = [{"type": "function", "function": {"name": "open-meteo__geocoding", "description": "Find a place", "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}}]
HISTORY = [ChatMessage("user", "weather in Cary?"),
           ChatMessage("assistant", "", tool_calls=({"id": "c1", "name": "open-meteo__geocoding", "arguments": {"name": "Cary"}},)),
           ChatMessage("tool", "Result of x: {...}", tool_call_id="c1", tool_name="open-meteo__geocoding")]


async def collect(it): return [c async for c in it]


# ====================================================================== Ollama
def ollama_app(seen, *, calls=None, status=200, body=None, caps=("completion", "tools")):
    app = FastAPI()
    @app.post("/api/chat")
    async def chat(req: Request):
        seen.append(await req.json())
        if status != 200: return JSONResponse(body or {"error": "boom"}, status_code=status)
        async def gen():
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": False}) + "\n"
            if calls is not None: yield json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": calls}, "done": False}) + "\n"
            yield json.dumps({"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop", "prompt_eval_count": 40, "eval_count": 7}) + "\n"
        return StreamingResponse(gen(), media_type="application/x-ndjson")
    @app.post("/api/show")
    async def show(req: Request): return {"capabilities": list(caps)}
    return app


async def test_ollama_sends_tools_and_tool_messages_and_reads_structured_calls():
    seen = []
    calls = [{"function": {"name": "open-meteo__geocoding", "arguments": {"name": "Cary"}}}, {"function": {"name": "open-meteo__geocoding", "arguments": {"name": "Raleigh"}}}]
    with serve(ollama_app(seen, calls=calls)) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}")
        chunks = await collect(p.chat_stream("m", HISTORY, tools=TOOLS))
        await p.aclose()
    body = seen[0]
    assert body["tools"] == TOOLS and body["stream"] is True
    assert body["messages"][1]["tool_calls"] == [{"function": {"name": "open-meteo__geocoding", "arguments": {"name": "Cary"}}}]
    assert body["messages"][2] == {"role": "tool", "content": "Result of x: {...}", "tool_name": "open-meteo__geocoding"}
    got = [c for c in chunks if c.tool_calls]
    assert len(got) == 1 and [(c["name"], c["arguments"]) for c in got[0].tool_calls] == [("open-meteo__geocoding", {"name": "Cary"}), ("open-meteo__geocoding", {"name": "Raleigh"})]
    assert chunks[-1].done and chunks[-1].prompt_tokens == 40

async def test_ollama_without_tools_sends_none_and_returns_no_calls():
    seen = []
    with serve(ollama_app(seen)) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}")
        chunks = await collect(p.chat_stream("m", [ChatMessage("user", "hi")]))
        await p.aclose()
    assert "tools" not in seen[0] and not any(c.tool_calls for c in chunks)

async def test_ollama_reports_that_a_model_has_no_tool_support_in_words_the_orchestrator_can_recognise():
    seen = []
    with serve(ollama_app(seen, status=400, body={"error": "registry.ollama.ai/library/tiny does not support tools"})) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}")
        with pytest.raises(ProviderError) as ei: await collect(p.chat_stream("tiny", HISTORY, tools=TOOLS))
        await p.aclose()
    assert ei.value.status == 400 and "tool" in str(ei.value).lower()

async def test_ollama_capability_probe_says_whether_tools_are_supported_and_unknown_when_it_cannot_tell():
    with serve(ollama_app([], caps=("completion", "tools"))) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}"); c = await p.model_capabilities("m"); await p.aclose()
    assert c.tools is True
    with serve(ollama_app([], caps=("completion",))) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}"); c = await p.model_capabilities("m"); await p.aclose()
    assert c.tools is False
    app = FastAPI()
    @app.post("/api/show")
    async def old(): return {"details": {}}                                                       # an old engine: no capabilities field
    with serve(app) as port:
        p = OllamaProvider(f"http://127.0.0.1:{port}"); c = await p.model_capabilities("m"); await p.aclose()
    assert c.tools is None                                                                         # unknown is never turned into False or True
    p = OllamaProvider("http://127.0.0.1:1"); assert (await p.model_capabilities("m")).tools is None; await p.aclose()


# ====================================================================== OpenAI-compatible
def sse(*events): return "".join(f"data: {e if isinstance(e, str) else json.dumps(e)}\n\n" for e in events)

def openai_app(seen, *, stream_events=None, status=200, body=None):
    app = FastAPI()
    @app.post("/v1/chat/completions")
    async def chat(req: Request):
        seen.append(await req.json())
        if status != 200: return JSONResponse(body or {"error": {"message": "bad"}}, status_code=status)
        return StreamingResponse(iter([sse(*stream_events)]), media_type="text/event-stream")
    return app

def delta(**d): return {"choices": [{"index": 0, "delta": d, "finish_reason": None}]}


async def test_openai_compatible_sends_tools_and_tool_messages_in_the_standard_shape():
    seen = []
    with serve(openai_app(seen, stream_events=[delta(content="hi"), {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}, "[DONE]"])) as port:
        p = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", provider_id="x")
        await collect(p.chat_stream("m", HISTORY, tools=TOOLS)); await p.aclose()
    b = seen[0]
    assert b["tools"] == TOOLS
    assert b["messages"][1] == {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "open-meteo__geocoding", "arguments": '{"name": "Cary"}'}}]}
    assert b["messages"][2] == {"role": "tool", "tool_call_id": "c1", "content": "Result of x: {...}"}

async def test_openai_compatible_assembles_calls_that_arrive_in_fragments_including_parallel_ones():
    seen = []
    events = [delta(role="assistant", content=None),
              delta(tool_calls=[{"index": 0, "id": "call_a", "type": "function", "function": {"name": "open-meteo__geocoding", "arguments": ""}}]),
              delta(tool_calls=[{"index": 0, "function": {"arguments": '{"name": "Ca'}}]),
              delta(tool_calls=[{"index": 1, "id": "call_b", "type": "function", "function": {"name": "open-meteo__geocoding", "arguments": '{"name": "Raleigh"}'}}]),
              delta(tool_calls=[{"index": 0, "function": {"arguments": 'ry"}'}}]),
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 55, "completion_tokens": 12}}, "[DONE]"]
    with serve(openai_app(seen, stream_events=events)) as port:
        p = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", provider_id="x")
        chunks = await collect(p.chat_stream("m", HISTORY, tools=TOOLS)); await p.aclose()
    calls = [c for c in chunks if c.tool_calls]
    assert len(calls) == 1
    assert calls[0].tool_calls == [{"id": "call_a", "name": "open-meteo__geocoding", "arguments": '{"name": "Cary"}'}, {"id": "call_b", "name": "open-meteo__geocoding", "arguments": '{"name": "Raleigh"}'}]
    assert chunks[-1].done

async def test_a_native_reply_that_is_plain_text_has_no_calls():
    with serve(openai_app([], stream_events=[delta(content="It is 21 degrees."), "[DONE]"])) as port:
        p = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", provider_id="x")
        chunks = await collect(p.chat_stream("m", [ChatMessage("user", "hi")], tools=TOOLS)); await p.aclose()
    assert "".join(c.delta for c in chunks) == "It is 21 degrees." and not any(c.tool_calls for c in chunks)

async def test_openai_compatible_http_errors_keep_the_servers_explanation():
    with serve(openai_app([], status=400, body={"error": {"message": "This model does not support tools"}})) as port:
        p = OpenAICompatProvider(f"http://127.0.0.1:{port}/v1", provider_id="x")
        with pytest.raises(ProviderError) as ei: await collect(p.chat_stream("m", HISTORY, tools=TOOLS))
        await p.aclose()
    assert ei.value.status == 400 and "does not support tools" in str(ei.value)

async def test_capability_of_an_openai_compatible_engine_is_unknown_not_assumed():
    p = OpenAICompatProvider("http://127.0.0.1:1/v1", provider_id="x")
    assert (await p.model_capabilities("m")).tools is None; await p.aclose()
