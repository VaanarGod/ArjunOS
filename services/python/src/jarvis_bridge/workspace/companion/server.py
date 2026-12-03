# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus companion/routes.py (/api/companion/ping, /info, /models; chat-scoped bearer tokens) plus the
# chat endpoint and the small web app a paired phone uses. It listens on its own port so the main bridge stays
# loopback-only.
"""Remote access: a second, chat-only listener for paired phones on home Wi-Fi or Tailscale."""
from __future__ import annotations
import asyncio, base64, binascii, contextlib, json, time
from collections import defaultdict, deque
from pathlib import Path
from typing import AsyncIterator, Literal
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from ...inference.base import ChatMessage
from ..cloud.presets import is_cloud_key
from ...security.untrusted import wrap_untrusted
from .pairing import TokenStore, valid_client_host
from .chatsync import MAX_CHAT_FILE, clean_appearance

PAGE = Path(__file__).with_name("web.html")
MAX_BODY = 512 * 1024
MAX_IMAGE_B64 = 2_800_000                       # one photo, base64 (about 2 MB of JPEG; the phone sends ~1280 px JPEGs well under this)
MAX_CHAT = 12 * 1024 * 1024                     # a chat request with up to four photos
MAX_AUDIO = 8 * 1024 * 1024                     # push-to-talk recordings (16 kHz mono WAV: about four minutes)
FAIL_WINDOW, FAIL_LIMIT = 300, 10


class Msg(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=40_000)
    images: list[str] | None = Field(default=None, max_length=4)      # photos with a user message: JPEG or PNG, base64 (voice mode "what is this?")
    image_text: str | None = Field(default=None, max_length=20_000)   # text the phone read from those photos, for a model that can't see pictures

    @field_validator("images")
    @classmethod
    def _pictures_only(cls, v):
        if not v: return None
        for b in v:
            if len(b) > MAX_IMAGE_B64: raise ValueError("photo too large")
            try: head = base64.b64decode(b[:24], validate=True)
            except (binascii.Error, ValueError): raise ValueError("photos must be base64")
            if not (head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG")): raise ValueError("photos must be JPEG or PNG")
        return v


class ChatIn(BaseModel):
    model: str = Field(pattern=r"^[^|]{1,200}\|[^|]{1,300}$")
    messages: list[Msg] = Field(min_length=1, max_length=80)
    agent: str | None = Field(default=None, max_length=80)      # an agent's instructions only; phones never get tools
    voice: bool = False                                         # voice mode: the reply is spoken, so no hidden reasoning and a spoken style


VOICE_STYLE = ("This conversation is spoken aloud. Answer the way you would say it: short, natural sentences, the most useful part first, "
               "no tables, lists or code unless asked. Keep it brief unless the user asks for detail.")


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def _safe(fn, default=None):
    try: return fn()
    except Exception: return default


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
            path = request.url.path
            limit = (MAX_AUDIO if path == "/api/companion/voice/transcribe" else MAX_CHAT if path == "/api/companion/chat"
                     else MAX_CHAT_FILE if path.startswith("/api/companion/chats/") else MAX_BODY)
            if int(request.headers.get("content-length", "0")) > limit: return JSONResponse({"error": "too large"}, 413)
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
        # every address this Mac answers on (Wi-Fi first, then its .local name, then Tailscale), so the phone can use the
        # home network when it is on the same Wi-Fi and fall back to Tailscale elsewhere
        return {"ok": True, "name": "arjunos", "auth": "token", "device": request.state.device["name"],
                "addresses": await asyncio.to_thread(_mac_addresses, ws)}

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

    # ---- dashboard: what the Mac is doing (names and states only; never chat text, mail or files) ----
    def sharing() -> bool: return bool(getattr(ws, "companion", None) and ws.companion.share_activity)

    @app.get("/api/companion/status")
    async def status(request: Request):
        svc = ws.svc
        from ... import __version__
        voice = await asyncio.to_thread(lambda: _safe(svc.voice.status, {}))
        ts = getattr(ws, "tailscale", None)
        tsst = await ts.status() if ts else {}
        studio = getattr(svc, "studio", None)
        services = [
            {"id": "models", "title": "Local models", "on": bool(_safe(lambda: [e for e in svc.scanner.endpoints() if e.usable], []))},
            {"id": "cloud", "title": "Cloud models", "on": (not ws.offline) and bool(_safe(lambda: list(ws.cloud.usable_keys()), []))},
            {"id": "mail", "title": "Mail", "on": bool(_safe(lambda: ws.mail.configured, False))},
            {"id": "whatsapp", "title": "WhatsApp", "on": bool(_safe(lambda: studio._whatsapp_wanted(), False)) if studio else False},
            {"id": "mcp", "title": "MCP servers", "on": bool(_safe(lambda: [x for x in svc.mcp.status() if x.get("alive")], []))},
            {"id": "routines", "title": "Reminders and briefs", "on": bool(_safe(lambda: not svc.routine_store.paused, False))},
        ]
        return {"name": "arjunos", "version": __version__, "device": request.state.device["name"], "mac": _safe(_mac_name, "Mac"),
                "offline": ws.offline, "share_activity": sharing(), "services": services,
                "voice": {"stt": (voice.get("stt") or {}).get("active"), "tts": (voice.get("tts") or {}).get("active")},
                "tailscale": {k: tsst.get(k) for k in ("installed", "running", "state", "online", "ips", "dns_name", "tailnet", "detail")},
                "time": time.time()}

    @app.get("/api/companion/agents")
    async def agents():
        if not sharing(): return {"agents": [], "shared": False}
        studio = getattr(ws.svc, "studio", None)
        rows = _safe(lambda: studio.specialists.all(), []) if studio else []
        return {"shared": True, "agents": [{"id": a.get("id"), "name": a.get("name"), "icon": a.get("icon") or "person.crop.circle",
                                            "description": a.get("description") or "", "model": a.get("model") or ""} for a in rows if a.get("id")]}

    @app.get("/api/companion/activity")
    async def activity():
        if not sharing(): return {"shared": False, "crews": [], "tasks": [], "routines": []}
        svc = ws.svc
        crews = [{"id": c.id, "running": c.running, "finished_at": c.finished_at} for c in list(getattr(svc, "crews", {}).values())][-10:]
        rt = getattr(svc, "runtime", None)
        tasks = sorted(({"id": t.id, "agent": t.agent_id, "state": t.state.value, "started": t.started, "finished": t.finished,
                         "model": t.model_used} for t in (list(rt.tasks.values()) if rt else [])), key=lambda t: -(t["started"] or 0))[:20]
        routines = []
        for r in _safe(lambda: svc.routine_store.list(), []) or []:
            d = _safe(r.as_dict, {}) or {}
            routines.append({"id": d.get("id"), "title": d.get("title") or d.get("name") or d.get("kind"), "kind": d.get("kind"),
                             "enabled": d.get("enabled", True), "next_run": d.get("next_run") or d.get("next_at")})
        return {"shared": True, "crews": crews, "tasks": tasks, "routines": routines[:30]}

    # ---- voice: the Mac's own speech programs (Whisper / Kokoro / Piper); the phone falls back to its own when these are missing ----
    @app.get("/api/companion/voice/status")
    async def voice_status():
        st = await asyncio.to_thread(lambda: _safe(ws.svc.voice.status, {}))
        stt = st.get("stt") or {}; tts = st.get("tts") or {}
        return {"stt": {"active": stt.get("active"), "mac_ready": stt.get("active") in ("whisper", "parakeet")},
                "tts": {"active": tts.get("active"), "mac_ready": tts.get("active") in ("kokoro", "piper"),
                        "voice": tts.get("kokoro_voice") if tts.get("active") == "kokoro" else None}}

    @app.post("/api/companion/voice/transcribe")
    async def voice_transcribe(request: Request):
        from ...voice.engines import VoiceError
        data = await request.body()
        if len(data) > MAX_AUDIO: raise HTTPException(413, "The recording is too long.")
        try: out = await asyncio.to_thread(ws.svc.voice.transcribe, data, None)
        except VoiceError as e: raise HTTPException(e.status, str(e))
        ws.audit(decision="remote_voice_transcribed", target=request.state.device["id"], detail={"engine": out.get("engine"), "bytes": len(data)})
        return out

    @app.post("/api/companion/voice/speak")
    async def voice_speak(b: SpeakIn):
        from fastapi.responses import Response
        from ...voice.engines import VoiceError
        try: wav = await asyncio.to_thread(ws.svc.voice.speak, b.text)
        except VoiceError as e: raise HTTPException(e.status, str(e))
        return Response(content=wav, media_type="audio/wav")

    # ---- chat history shared with the Mac app (same JSON files; the newer copy wins) ----
    def chats(): return ws.companion.chats

    @app.get("/api/companion/chats")
    async def chat_list(): return {"chats": await asyncio.to_thread(chats().list)}

    @app.get("/api/companion/chats/{cid}")
    async def chat_get(cid: str):
        from fastapi.responses import Response
        raw = await asyncio.to_thread(chats().get, cid)
        if raw is None: raise HTTPException(404, "No such chat on the Mac.")
        return Response(content=raw, media_type="application/json")

    @app.put("/api/companion/chats/{cid}")
    async def chat_put(cid: str, request: Request):
        code, out = await asyncio.to_thread(chats().put, cid, await request.body())
        if code == 200: ws.audit(decision="remote_chat_synced", target=request.state.device["id"])
        return JSONResponse(out, code)

    @app.delete("/api/companion/chats/{cid}")
    async def chat_delete(cid: str, request: Request):
        ok = await asyncio.to_thread(chats().delete, cid)
        if ok: ws.audit(decision="remote_chat_deleted", target=request.state.device["id"], detail={"chat": cid})
        return {"removed": ok}

    # ---- appearance (design + black tint), shared with the Mac ----
    @app.get("/api/companion/appearance")
    async def appearance(): return {"appearance": ws.companion.appearance}

    @app.put("/api/companion/appearance")
    async def appearance_put(request: Request):
        try: body = await request.json()
        except ValueError: raise HTTPException(400, "not JSON")
        if not isinstance(body, dict) or clean_appearance(body) is None: raise HTTPException(422, "Unknown design or tint.")
        return {"appearance": ws.companion.set_appearance({**body, "source": "phone"})}

    @app.post("/api/companion/chat")
    async def chat(c: ChatIn, request: Request):
        key, _, model = c.model.partition("|")
        if is_cloud_key(key) and ws.offline: raise HTTPException(409, "Offline mode is on.")
        try: prov = ws.svc.provider_for(key)
        except Exception: raise HTTPException(404, "That model isn't available.")
        if not getattr(prov, "local", True) and not is_cloud_key(key): raise HTTPException(409, "That provider isn't allowed from a phone.")
        if sum(len(m.images or ()) for m in c.messages) > 4: raise HTTPException(413, "At most 4 photos at a time.")
        sees = None
        if any(m.images for m in c.messages):
            try:
                info = next((x for x in await prov.list_models() if x.id == model), None)
                sees = info.capabilities.vision if info else None
            except Exception: sees = None
        def as_msg(m: Msg) -> ChatMessage:
            if m.role != "user" or not m.images: return ChatMessage(m.role, m.content)
            if sees is not False: return ChatMessage(m.role, m.content, images_b64=tuple(m.images))
            # this model can't see pictures: give it the text the phone read from them instead (like the Mac's "Read as text")
            note = (wrap_untrusted("photo", "Text read from the attached photo(s):\n" + m.image_text) if (m.image_text or "").strip()
                    else f"(The user attached {len(m.images)} photo(s) that this model cannot see. Say so briefly and suggest picking a model that can see pictures.)")
            return ChatMessage(m.role, (m.content + "\n\n" + note).strip())
        msgs = [as_msg(m) for m in c.messages]
        if c.agent:
            studio = getattr(ws.svc, "studio", None)
            a = _safe(lambda: studio.specialists.get(c.agent)) if studio and sharing() else None
            if a is None: raise HTTPException(404, "That agent isn't shared with this phone.")
            if a.get("system_prompt"): msgs.insert(0, ChatMessage("system", a["system_prompt"]))
        if c.voice: msgs.insert(0, ChatMessage("system", VOICE_STYLE))
        opts = {"think": False} if c.voice else {}                     # a thinking model otherwise reasons silently before the first spoken word
        stream = lambda mdl, ms, **o: prov.chat_stream(mdl, ms, **o)
        turn = ws.turn(key, stream, model, msgs)                       # skills and learning, same as the Mac; no tools at all
        ws.audit(decision="remote_chat", target=request.state.device["id"])

        async def sse() -> AsyncIterator[str]:
            try:
                async for ch in prov.chat_stream(model, turn.messages, **opts):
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


_ADDR_CACHE: dict = {"at": 0.0, "list": []}


def _mac_addresses(ws) -> list[str]:
    if time.time() - _ADDR_CACHE["at"] < 30: return _ADDR_CACHE["list"]
    from .pairing import lan_ip_candidates, is_tailscale
    comp = getattr(ws, "companion", None)
    ips = _safe(lambda: list(comp._addresses()) if comp is not None and hasattr(comp, "_addresses") else lan_ip_candidates(), []) or []
    lan = [ip for ip in ips if not is_tailscale(ip)]
    out = lan + ([n] if (n := _safe(_local_host_name)) else []) + [ip for ip in ips if is_tailscale(ip)]
    _ADDR_CACHE.update(at=time.time(), list=out)
    return out


def _local_host_name() -> str | None:
    import subprocess, re
    out = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=3).stdout.strip()
    return f"{out}.local" if out and re.fullmatch(r"[A-Za-z0-9-]{1,63}", out) else None


def _mac_name() -> str:
    import subprocess, socket
    try:
        out = subprocess.run(["/usr/sbin/scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out: return out[:80]
    except Exception: pass
    return socket.gethostname().split(".")[0][:80]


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
