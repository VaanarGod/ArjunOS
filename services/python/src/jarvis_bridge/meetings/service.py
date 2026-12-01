# SPDX-License-Identifier: AGPL-3.0-only
"""Saved meetings (state/meetings/<id>/) and the after-call job: transcribe both tracks, then write notes with a local model.

Each meeting folder holds meta.json, transcript.json and summary.md while recording/processing also you.wav and others.wav.
The recordings are deleted once the transcript is saved; the transcript and notes stay until the user deletes the meeting.
"""
from __future__ import annotations
import asyncio, json, os, re, secrets, shutil, time
from pathlib import Path
from ..inference.base import ChatMessage, collect, task_opts
from ..security.untrusted import wrap_untrusted
from ..workspace.textutil import strip_think
from .transcribe import Segment, Track, TranscribeError, merge, to_markdown, transcribe_track

ID = re.compile(r"^[a-z0-9]{12}$")
TRACKS = {"you": "You", "others": "Others"}
STATES = ("recording", "transcribing", "summarizing", "done", "failed")
PART_CHARS = 8000                       # transcript text per model call (fits an 8k context with room for the notes)
MAX_PARTS = 12                          # longer meetings: the notes of every part are still combined, parts are just larger

SYSTEM = ("You write meeting notes from a call transcript. Lines start with [mm:ss] and the speaker: 'You' is the person you work for, "
          "'Others' is everyone else on the call. Use only what the transcript says; never invent names, numbers or dates.")
FINAL = ("Write the notes in Markdown. First line exactly: 'Title: <a short title, at most 8 words>'. Then these sections, leaving out any with "
         "nothing in it: '## Summary' (3 to 6 sentences), '## Key points', '## Decisions', '## Action items' (as '- [ ] who: what, by when if said'), "
         "'## Open questions'.")
PART = "These are part {i} of {n} of a longer call. Write short bullet notes of what was discussed, decided and promised in this part only."


class MeetingError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message); self.status = status


class Meetings:
    def __init__(self, state_dir: str | Path, *, engines=None, llm_for=None, default_model=lambda: "", audit=None, clock=time.time):
        self.root = Path(state_dir) / "meetings"
        self.engines, self.llm_for, self.default_model, self.audit, self.clock = engines, llm_for, default_model, audit, clock
        self._tasks: dict = {}
        self._recovered = False

    # ------------------------------------------------------------------ store
    def _dir(self, mid: str) -> Path:
        if not ID.match(mid or ""): raise MeetingError(404, "No such meeting.")
        d = self.root / mid
        if not (d / "meta.json").is_file(): raise MeetingError(404, "No such meeting.")
        return d

    def _meta(self, d: Path) -> dict: return json.loads((d / "meta.json").read_text())

    def _save(self, d: Path, meta: dict) -> dict:
        tmp = d / "meta.json.tmp"; tmp.write_text(json.dumps(meta, indent=1)); os.chmod(tmp, 0o600); tmp.replace(d / "meta.json")
        return meta

    def _update(self, mid: str, **kw) -> dict:
        d = self._dir(mid); m = self._meta(d); m.update(kw); return self._save(d, m)

    def _recover(self) -> None:
        """A bridge that stopped mid-job leaves meetings 'transcribing' or 'summarizing': show them as failed with Try again."""
        if self._recovered: return
        self._recovered = True
        for d in self.root.glob("*/meta.json") if self.root.is_dir() else []:
            try: m = json.loads(d.read_text())
            except (OSError, ValueError): continue
            if m.get("status") in ("transcribing", "summarizing") and m.get("id") not in self._tasks:
                m.update(status="failed", error="ArjunOS stopped before this meeting was finished. Press Try again."); self._save(d.parent, m)

    def list(self) -> list:
        self._recover()
        out = []
        for p in self.root.glob("*/meta.json") if self.root.is_dir() else []:
            try: out.append(json.loads(p.read_text()))
            except (OSError, ValueError): continue
        return sorted(out, key=lambda m: m.get("started", 0), reverse=True)

    def get(self, mid: str) -> dict:
        self._recover()
        d = self._dir(mid); m = self._meta(d)
        t = d / "transcript.json"; s = d / "summary.md"
        m["transcript"] = json.loads(t.read_text()) if t.is_file() else []
        m["summary"] = s.read_text() if s.is_file() else ""
        return m

    def start(self, app: str, title: str = "") -> dict:
        self.root.mkdir(parents=True, exist_ok=True); os.chmod(self.root, 0o700)
        mid = secrets.token_hex(6); d = self.root / mid; d.mkdir(mode=0o700)
        now = self.clock()
        app = (app or "").strip()[:60] or "Call"
        meta = {"id": mid, "app": app, "title": (title or "").strip()[:200] or f"{app} meeting", "started": now, "ended": None, "duration": 0,
                "status": "recording", "error": None, "model": None, "segments": 0}
        self._save(d, meta)
        self._log("start", mid, app=app)
        return meta | {"audio_dir": str(d), "files": {k: str(d / f"{k}.wav") for k in TRACKS}}

    def rename(self, mid: str, title: str) -> dict:
        title = (title or "").strip()[:200]
        if not title: raise MeetingError(422, "A meeting needs a title.")
        return self._update(mid, title=title, titled_by_user=True)

    def delete(self, mid: str) -> None:
        d = self._dir(mid)
        t = self._tasks.pop(mid, None)
        if t: t.cancel()
        shutil.rmtree(d, ignore_errors=True); self._log("delete", mid)

    # ------------------------------------------------------------------ the job
    def finish(self, mid: str, model: str = "", *, retry: bool = False) -> dict:
        d = self._dir(mid); m = self._meta(d)
        if mid in self._tasks and not self._tasks[mid].done(): return m
        if not retry and m.get("status") != "recording": raise MeetingError(409, "This meeting was already finished.")
        model = model or m.get("model") or self.default_model() or ""
        has_transcript = (d / "transcript.json").is_file()
        m.update(status="summarizing" if has_transcript else "transcribing", error=None, model=model or None,
                 ended=m.get("ended") or self.clock())
        m["duration"] = int(m["ended"] - m["started"])
        self._save(d, m)
        self._tasks[mid] = asyncio.get_running_loop().create_task(self._run(mid))
        return m

    async def _run(self, mid: str) -> None:
        try:
            d = self._dir(mid)
            if not (d / "transcript.json").is_file():
                segs = await asyncio.to_thread(self._transcribe, d)
                (d / "transcript.json").write_text(json.dumps([s.as_dict() for s in segs]))
                for k in TRACKS: (d / f"{k}.wav").unlink(missing_ok=True)          # the transcript is kept; the recordings are not
                self._update(mid, status="summarizing", segments=len(segs))
            segs = [Segment(**s) for s in json.loads((d / "transcript.json").read_text())]
            if not segs:
                self._update(mid, status="done", error="Nobody was heard in this recording, so there is nothing to summarize."); return
            notes = await self._summarize(self._meta(d).get("model") or "", to_markdown(segs))
            title, body = _split_title(notes)
            (d / "summary.md").write_text(body)
            m = self._meta(d)
            self._update(mid, status="done", error=None, title=m["title"] if m.get("titled_by_user") or not title else title)
            self._log("done", mid, segments=len(segs))
        except asyncio.CancelledError: raise
        except MeetingError as e:
            if e.status != 404: self._fail(mid, str(e))
        except TranscribeError as e: self._fail(mid, str(e))
        except Exception as e:                                                         # a model or speech program failing must not lose the meeting
            self._fail(mid, f"Something went wrong: {str(e)[:300] or type(e).__name__}. Press Try again.")
        finally: self._tasks.pop(mid, None)

    def _fail(self, mid: str, why: str) -> None:
        try: self._update(mid, status="failed", error=why); self._log("failed", mid)
        except MeetingError: pass

    def _transcribe(self, d: Path) -> list:
        engines = self.engines() if callable(self.engines) else self.engines          # the voice engines are created after us
        if engines is None: raise TranscribeError("Speech recognition isn't available in this bridge.")
        tracks = {k: d / f"{k}.wav" for k in TRACKS if (d / f"{k}.wav").is_file() and (d / f"{k}.wav").stat().st_size > 44}
        if not tracks: raise TranscribeError("Nothing was recorded. Check that ArjunOS may use the microphone and record the screen's sound in System Settings → Privacy & Security.")
        got = {k: transcribe_track(engines, Track(p), TRACKS[k]) for k, p in tracks.items()}
        return merge(got.get("you", []), got.get("others", []))

    async def _summarize(self, model: str, transcript: str) -> str:
        if not model: raise MeetingError(409, "Pick a local model for meeting notes (Meetings → Model), then press Try again.")
        llm = self.llm_for(model)
        parts = _parts(transcript)
        if len(parts) == 1:
            return await llm([{"role": "system", "content": SYSTEM}, {"role": "user", "content": wrap_untrusted("meeting transcript", parts[0])},
                              {"role": "user", "content": FINAL}], max_tokens=1200)
        notes = []
        for i, p in enumerate(parts, 1):
            notes.append(await llm([{"role": "system", "content": SYSTEM}, {"role": "user", "content": wrap_untrusted(f"meeting transcript part {i}", p)},
                                    {"role": "user", "content": PART.format(i=i, n=len(parts))}], max_tokens=500))
        joined = "\n\n".join(f"Part {i}:\n{n}" for i, n in enumerate(notes, 1))
        return await llm([{"role": "system", "content": SYSTEM}, {"role": "user", "content": wrap_untrusted("notes on each part of the meeting", joined)},
                          {"role": "user", "content": FINAL}], max_tokens=1200)

    def _log(self, what: str, mid: str, **detail) -> None:
        if self.audit:
            try: self.audit(actor="user", decision="allowed", tool_id=f"meetings:{what}", target=mid, outcome="ok", detail=detail)
            except Exception: pass


def _parts(text: str) -> list:
    size = max(PART_CHARS, -(-len(text) // MAX_PARTS))
    if len(text) <= size: return [text]
    out, cur = [], ""
    for line in text.splitlines():
        if cur and len(cur) + len(line) > size: out.append(cur); cur = ""
        cur += line[:size] + "\n"
    return out + ([cur] if cur.strip() else [])


def _split_title(notes: str) -> tuple:
    notes = strip_think(notes or "").strip()
    m = re.match(r"^\s*\**title\**\s*:\s*(.+?)\s*$", notes.splitlines()[0] if notes else "", re.I)
    if not m: return "", notes
    title = m.group(1).strip("*#\"' ")[:120]
    return title, "\n".join(notes.splitlines()[1:]).strip()


def make_llm_for(svc):
    """Meeting notes are written by LOCAL models only: hosted models and subscription CLIs are refused."""
    from ..workspace.cloud.presets import is_cloud_key

    def llm_for(ref: str):
        key, _, model = (ref or "").partition("|")
        if not key or not model: raise MeetingError(409, "Pick a local model for meeting notes, then press Try again.")
        if is_cloud_key(key) or key.startswith("cli:"): raise MeetingError(409, "Meetings stay on this Mac: pick a local model for the notes.")
        try: prov = svc.provider_for(key)
        except Exception: raise MeetingError(409, "That model isn't available right now. Start it (or pick another local model), then press Try again.")
        if not getattr(prov, "local", True): raise MeetingError(409, "Meetings stay on this Mac: pick a local model for the notes.")

        async def call(messages, *, max_tokens=1024, temperature=0.2, timeout=300):
            msgs = [ChatMessage(m["role"], str(m.get("content") or "")) for m in messages]
            text, last = await asyncio.wait_for(collect(prov.chat_stream(model, msgs, **task_opts(max_tokens, temperature=temperature))), timeout)
            if getattr(last, "error", None) and not text: raise MeetingError(502, f"The model didn't answer: {last.error}")
            return strip_think(text)
        return call
    return llm_for
