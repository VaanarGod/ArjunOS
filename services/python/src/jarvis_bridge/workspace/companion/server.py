# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus companion/routes.py (/api/companion/ping, /info, /models; chat-scoped bearer tokens) plus the
# chat endpoint and the small web app a paired phone uses. It listens on its own port so the main bridge stays
# loopback-only.
"""Remote access: a second, chat-only listener for paired phones on home Wi-Fi or Tailscale."""
from __future__ import annotations
import asyncio, contextlib, json, time
from collections import defaultdict, deque
from pathlib import Path
from typing import AsyncIterator, Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from ...inference.base import ChatMessage
from ..cloud.presets import is_cloud_key
from .pairing import TokenStore, valid_client_host

PAGE = Path(__file__).with_name("web.html")
MAX_BODY = 512 * 1024
FAIL_WINDOW, FAIL_LIMIT = 300, 10


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=40_000)


class ChatIn(BaseModel):
    model: str = Field(pattern=r"^[^|]{1,200}\|[^|]{1,300}$")
    messages: list[Msg] = Field(min_length=1, max_length=80)


def _host_of(request: Request) -> str:
    h = request.headers.get("host") or ""
    return h.rsplit(":", 1)[0] if not h.startswith("[") else ""


def create_companion_app(ws, tokens: TokenStore) -> FastAPI:
    app = FastAPI(title="ArjunOS remote", docs_url=None, redoc_url=None, openapi_url=None)
    fails: dict[str, deque] = defaultdict(deque)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = _host_of(request)
        if not valid_client_host(host): return JSONResponse({"error": "bad host"}, 421)             # DNS-rebinding defence
        origin = request.headers.get("origin")
        if origin and origin != f"http://{request.headers.get('host')}": return JSONResponse({"error": "cross-origin"}, 403)
        try:
            if int(request.headers.get("content-length", "0")) > MAX_BODY: return JSONResponse({"error": "too large"}, 413)
        except ValueError: return JSONResponse({"error": "bad length"}, 400)
        if request.url.path == "/" or request.url.path == "/manifest.json":
            return await call_next(request)                                                         # the page itself holds no data
        ip = request.client.host if request.client else "?"
        q = fails[ip]
        while q and q[0] < time.time() - FAIL_WINDOW: q.popleft()
        if len(q) >= FAIL_LIMIT: return JSONResponse({"error": "too many attempts, wait a few minutes"}, 429)
        auth = request.headers.get("authorization") or ""
        row = tokens.check(auth[7:]) if auth.startswith("Bearer ") else None
        if not row or "chat" not in (row.get("scopes") or ""):
            q.append(time.time()); return JSONResponse({"error": "unauthorized"}, 401)
        request.state.device = row
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/", response_class=HTMLResponse)
    async def page():
        return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers={
            "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    @app.get("/manifest.json")
    async def manifest():
        return {"name": "ArjunOS", "short_name": "ArjunOS", "start_url": "/", "display": "standalone", "background_color": "#101014", "theme_color": "#101014"}

    @app.get("/api/companion/ping")
    async def ping(request: Request):
        return {"ok": True, "name": "arjunos", "auth": "token", "device": request.state.device["name"]}

    @app.get("/api/companion/info")
    async def info(request: Request):
        return {"name": "arjunos", "device": request.state.device["name"], "capabilities": {"chat": True, "streaming": True},
                "offline": ws.offline}

    async def usable_models() -> list[dict]:
        out = []
        svc = ws.svc
        for e in svc.scanner.endpoints():
            if not e.usable: continue
            try: ms = await svc.provider_for(e.key).list_models()
            except Exception: continue
            out += [{"ref": f"{e.key}|{m.id}", "id": m.id, "endpoint": e.key, "local": True} for m in ms if getattr(m, "local", True)]
        if not ws.offline:
            for r in await ws.model_rows():
                if r.get("id"): out.append({"ref": f"{r['endpoint']}|{r['id']}", "id": r["id"], "endpoint": r["endpoint"], "local": False})
        return out

    @app.get("/api/companion/models")
    async def models(): return {"models": await usable_models()}

    @app.post("/api/companion/chat")
    async def chat(c: ChatIn, request: Request):
        key, _, model = c.model.partition("|")
        if is_cloud_key(key) and ws.offline: raise HTTPException(409, "Offline mode is on.")
        try: prov = ws.svc.provider_for(key)
        except Exception: raise HTTPException(404, "That model isn't available.")
        if not getattr(prov, "local", True) and not is_cloud_key(key): raise HTTPException(409, "That provider isn't allowed from a phone.")
        msgs = [ChatMessage(m.role, m.content) for m in c.messages]
        stream = lambda mdl, ms, **o: prov.chat_stream(mdl, ms, **o)
        turn = ws.turn(key, stream, model, msgs)                       # persona, skills and learning, same as the Mac; no tools at all
        ws.audit(decision="remote_chat", target=request.state.device["id"])

        async def sse() -> AsyncIterator[str]:
            try:
                async for ch in prov.chat_stream(model, turn.messages):
                    if getattr(ch, "error", None):
                        ev = {"error": str(ch.error)}; turn.see(ev); yield "data: " + json.dumps(ev) + "\n\n"; break
                    if ch.delta:
                        ev = {"delta": ch.delta}; turn.see(ev); yield "data: " + json.dumps(ev) + "\n\n"
                    if getattr(ch, "done", False): break
                turn.finish()
                yield "data: " + json.dumps({"done": True}) + "\n\n"
            except Exception as e:
                yield "data: " + json.dumps({"error": f"{type(e).__name__}"}) + "\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    return app


class _QuietServer:
    """uvicorn without its signal handlers, so stopping remote access never touches the main bridge."""
    def __init__(self, app, host: str, port: int):
        import uvicorn
        class S(uvicorn.Server):
            def install_signal_handlers(self): pass
            @contextlib.contextmanager
            def capture_signals(self): yield
        self.server = S(uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False, lifespan="off"))
        self.task: asyncio.Task | None = None

    async def start(self):
        self.task = asyncio.create_task(self.server.serve())
        for _ in range(50):
            if self.server.started: return
            if self.task.done():
                exc = self.task.exception() if not self.task.cancelled() else None
                raise OSError(f"Couldn't open the port: {exc or 'the server stopped'}")
            await asyncio.sleep(0.05)

    async def stop(self):
        self.server.should_exit = True
        if self.task:
            with contextlib.suppress(Exception): await asyncio.wait_for(self.task, 5)
