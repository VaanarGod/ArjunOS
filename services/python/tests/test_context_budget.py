"""Context-window awareness: budgets shrink to the model's window, history is trimmed oldest-first, Ollama gets num_ctx."""
import json
from jarvis_bridge.chat.budget import plan, trim_history, effective_window, CHARS_PER_TOKEN, REPLY_TOKENS, OVERHEAD_TOKENS, FLOORS
from jarvis_bridge.inference.base import ChatMessage
from mockservers import serve, fake_ollama

CFG = {"files": 12000, "page": 16000, "vault": 6000, "knowledge": 3000}


def test_window_and_num_ctx():
    assert effective_window(131072, 8192, engine_sets_window=True) == (8192, 8192)       # capped: big windows cost memory
    assert effective_window(4096, 8192, engine_sets_window=True) == (4096, 4096)         # never more than the model has
    assert effective_window(None, 8192, engine_sets_window=True) == (8192, 8192)         # Ollama, unknown: still beats its default
    assert effective_window(None, 8192, engine_sets_window=False) == (None, None)        # other servers size it themselves


def test_big_window_changes_nothing_small_window_shrinks_present_sources_only():
    assert plan(CFG, window=None, num_ctx=None, history_chars=0, present={"files"}).chars == CFG
    big = plan(CFG, window=65536, num_ctx=65536, history_chars=5000, present={"files", "page"})
    assert big.chars == CFG and not big.reduced and big.history_limit is None and big.notice() is None
    small = plan(CFG, window=4096, num_ctx=4096, history_chars=0, present={"files", "page"})
    room = int((4096 - REPLY_TOKENS - OVERHEAD_TOKENS) * CHARS_PER_TOKEN)
    assert set(small.reduced) == {"files", "page"} and small.chars["vault"] == 6000          # absent sources are untouched
    assert small.chars["files"] + small.chars["page"] <= room + FLOORS["files"]
    assert "4,096 tokens" in small.notice() and "attached files" in small.notice()


def test_settings_are_the_ceiling():
    p = plan({"files": 2000, "page": 2000, "vault": 600, "knowledge": 600}, window=8192, num_ctx=8192, history_chars=0, present={"files"})
    assert p.chars["files"] == 2000 and not p.reduced


def test_long_history_is_limited_and_trimmed_oldest_first():
    p = plan(CFG, window=4096, num_ctx=4096, history_chars=50_000, present=set())
    assert p.history_limit is not None and p.history_limit < 50_000
    msgs = [ChatMessage("system", "rules")] + [ChatMessage("user" if i % 2 == 0 else "assistant", f"turn {i} " + "x" * 1000) for i in range(10)] + [ChatMessage("user", "now?")]
    out, dropped = trim_history(msgs, 3500)
    assert out[0].content == "rules" and out[-1].content == "now?" and dropped > 0
    assert out[1].role == "user"                                                            # never starts on an answer
    assert sum(len(m.content) for m in out[1:-1]) <= 3500
    assert trim_history(msgs, None) == (msgs, 0)


async def test_chat_sends_num_ctx_and_tells_the_user_when_files_were_cut(tmp_path):
    from test_api import Env
    fo = fake_ollama()
    with serve(fo) as p:
        e = Env(tmp_path, p)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            await c.put("/v1/settings", json={"context_max_tokens": 4096, "attachment_context_chars": 40000})
            info = (await c.get("/v1/context", params={"endpoint": e.key, "model": "llama3.2:3b"})).json()
            assert info["context_length"] == 8192 and info["window"] == 4096 and info["num_ctx"] == 4096 and info["room_chars"] > 0
            big = "Paragraph about warranty terms. " * 3000
            body = {"endpoint": e.key, "model": "llama3.2:3b", "messages": [{"role": "user", "content": "what is the warranty?",
                                                                           "attachments": [{"name": "manual.txt", "kind": "text", "text": big}]}]}
            async with c.stream("POST", "/v1/chat", json=body) as r:
                events = [json.loads(l[6:]) async for l in r.aiter_lines() if l.startswith("data: ")]
            assert any("context window is 4,096 tokens" in (ev.get("notice") or "") for ev in events)
            sent = fo.state.s["chats"][-1]
            assert sent["options"]["num_ctx"] == 4096
            assert sum(len(m["content"]) for m in sent["messages"]) < 4096 * CHARS_PER_TOKEN          # the whole prompt fits the window


# ---- round 32: ask Ollama for a window that fits the prompt, not the whole cap; thinking off unless switched on ----
def test_fit_num_ctx_picks_the_smallest_doubling_that_fits():
    from jarvis_bridge.chat.budget import fit_num_ctx
    from jarvis_bridge.inference.base import ChatMessage
    short = [ChatMessage("system", "rules " * 200), ChatMessage("user", "hi")]
    assert fit_num_ctx(short, 131072) == 8192
    assert fit_num_ctx(short, 4096) == 4096                                   # never above the cap
    long = [ChatMessage("user", "x" * 60_000)]                                # ~18.8K tokens + reply
    assert fit_num_ctx(long, 131072) == 32768
    assert fit_num_ctx(long, 16384) == 16384
    pics = [ChatMessage("user", "what is this?", images_b64=("a",) * 6)]     # 6 pictures ~ 9K tokens
    assert fit_num_ctx(pics, 131072) == 16384


async def test_chat_sizes_num_ctx_to_the_prompt_and_turns_thinking_off(tmp_path):
    from test_api import Env
    fo = fake_ollama()
    with serve(fo) as p:
        e = Env(tmp_path, p)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            await c.put("/v1/settings", json={"context_max_tokens": 131072})
            body = {"endpoint": e.key, "model": "llama3.2:3b", "messages": [{"role": "user", "content": "hello"}]}
            async with c.stream("POST", "/v1/chat", json=body) as r:
                [l async for l in r.aiter_lines()]
            sent = fo.state.s["chats"][-1]
            assert sent["options"]["num_ctx"] == 8192 and sent.get("think") is False
            await c.put("/v1/settings", json={"chat_thinking": True})
            async with c.stream("POST", "/v1/chat", json=body) as r:
                [l async for l in r.aiter_lines()]
            assert "think" not in fo.state.s["chats"][-1]
