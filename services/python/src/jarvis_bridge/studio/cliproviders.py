# SPDX-License-Identifier: Apache-2.0
# Adapted from Dodaios dodaios/agent_chat/runner_cli/claude.py (_plan_claude_code: `claude --print --output-format stream-json
# --verbose --include-partial-messages`, `--tools ""` to leave a turn without the CLI's own tools), claude_stream.py
# (stream_event → content_block_delta → text_delta), codex.py (`codex exec --json --skip-git-repo-check -c sandbox_mode=
# "read-only" -c approval_policy="never" -` with the prompt on stdin; translate_codex_line: item.completed agent_message,
# turn.completed usage, turn.failed / error). Apache-2.0, see NOTICE.
"""Use an existing Claude or ChatGPT subscription by driving the locally installed, already-logged-in Claude Code / Codex CLI.

ArjunOS never reads, copies or stores their credentials: it starts the CLI program, which uses its own login. The CLIs run
with their own tools switched off (Claude Code) or in a read-only sandbox (Codex) in an empty scratch folder, so they only
answer; ArjunOS's own tools and approvals still apply. Like any hosted model they get no computer control, knowledge base or
vault, and personal context only when you allow it (Settings → Subscriptions). Off until switched on.
"""
from __future__ import annotations
import asyncio, json, os, re, shutil
from pathlib import Path
from typing import AsyncIterator
from ..inference.base import Capabilities, ChatChunk, ChatMessage, ErrorKind, HealthStatus, ModelInfo, ProviderError

CLIS = {
    "claude": {"label": "Claude Code (your Claude subscription)", "binary": "claude",
               "models": ["sonnet", "opus", "haiku"], "status": ["auth", "status"]},
    "codex": {"label": "Codex (your ChatGPT subscription)", "binary": "codex",
              "models": ["default"], "status": ["login", "status"]},
}
TIMEOUT = 600.0


def key_for(cli: str) -> str: return f"cli:{cli}"
def is_cli_key(key: str) -> bool: return (key or "").startswith("cli:") and key[4:] in CLIS


def find_binary(name: str) -> str | None:
    home = Path.home()
    for c in (shutil.which(name, path="/opt/homebrew/bin:/usr/local/bin:/usr/bin"), str(home / ".local/bin" / name), str(home / ".claude/local" / name),
              str(home / ".npm-global/bin" / name)):
        if c and os.path.isfile(c) and os.access(c, os.X_OK): return c
    return None


def transcript(messages: list) -> tuple[str, str]:
    """(system text, conversation as plain text). The CLI gets the whole history each turn: it keeps no session (ephemeral)."""
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    turns = [m for m in messages if m.role in ("user", "assistant", "tool")]
    if len(turns) == 1 and turns[0].role == "user": return system, turns[0].content
    lines = []
    for m in turns:
        who = {"user": "User", "assistant": "Assistant", "tool": "Tool result"}[m.role]
        lines.append(f"### {who}\n{m.content}")
    return system, "Continue this conversation. Reply as the Assistant to the last User message only.\n\n" + "\n\n".join(lines)


def parse_claude_line(obj: dict) -> tuple[str, dict | None, str | None]:
    """(text delta, final usage or None, error or None) for one stream-json line."""
    t = obj.get("type")
    if t == "stream_event":
        ev = obj.get("event") or {}
        if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
            return ev["delta"].get("text") or "", None, None
        return "", None, None
    if t == "result":
        if obj.get("is_error"): return "", None, str(obj.get("result") or obj.get("subtype") or "Claude Code reported an error")
        u = obj.get("usage") or {}
        return "", {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens"), "result": obj.get("result") or ""}, None
    return "", None, None


def parse_codex_line(obj: dict) -> tuple[str, dict | None, str | None]:
    t = obj.get("type") or ""
    if t == "item.completed" and (obj.get("item") or {}).get("type") == "agent_message":
        return str(obj["item"].get("text") or ""), None, None
    if t == "turn.completed":
        u = obj.get("usage") or {}
        return "", {"prompt_tokens": u.get("input_tokens"), "completion_tokens": u.get("output_tokens")}, None
    if t == "turn.failed":
        e = obj.get("error"); return "", None, str(e.get("message") if isinstance(e, dict) else e or "Codex reported an error")
    return "", None, None


class CliProvider:
    """An InferenceProvider over a subscription CLI. local=False: the model runs at Anthropic / OpenAI."""
    version = "1"
    local = False

    def __init__(self, cli: str, scratch: Path, *, binary: str | None = None, runner=None):
        if cli not in CLIS: raise ValueError(cli)
        self.cli, self.id = cli, key_for(cli)
        self.display_name = CLIS[cli]["label"]
        self.scratch = Path(scratch); self.scratch.mkdir(parents=True, exist_ok=True)
        self.binary = binary or find_binary(CLIS[cli]["binary"])
        self._spawn = runner or _spawn

    async def health(self) -> HealthStatus:
        return HealthStatus(ok=bool(self.binary), detail=self.binary or "not installed")

    async def list_models(self) -> list:
        return [ModelInfo(id=m, provider_id=self.id, family=self.cli, capabilities=Capabilities(chat=True, streaming=True, tools=False, vision=False), local=False)
                for m in CLIS[self.cli]["models"]]

    def argv(self, model: str, system: str) -> list:
        if self.cli == "claude":
            a = [self.binary, "--print", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--tools", "",
                 "--no-session-persistence", "--permission-mode", "default"]
            if model and model != "default": a += ["--model", model]
            if system: a += ["--append-system-prompt", system]
            return a
        a = [self.binary, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"',
             "-c", 'web_search="disabled"', "--cd", str(self.scratch)]
        if model and model != "default": a += ["--model", model]
        return a + ["-"]

    async def chat_stream(self, model: str, messages: list, **opts) -> AsyncIterator[ChatChunk]:
        if not self.binary: raise ProviderError(ErrorKind.UNREACHABLE, f"{CLIS[self.cli]['binary']} is not installed")
        system, prompt = transcript(messages)
        if self.cli == "codex" and system: prompt = f"<instructions>\n{system}\n</instructions>\n\n{prompt}"
        parse = parse_claude_line if self.cli == "claude" else parse_codex_line
        usage, err, said = None, None, False
        async for line in self._spawn(self.argv(model, system), prompt, self.scratch):
            try: obj = json.loads(line)
            except ValueError: continue
            if not isinstance(obj, dict): continue
            text, u, e = parse(obj)
            if text: said = True; yield ChatChunk(delta=text)
            if u: usage = u
            if e: err = e
        if err and not said:
            kind = ErrorKind.AUTH if re.search(r"(?i)log ?in|auth|credential|subscription", err) else ErrorKind.HTTP
            raise ProviderError(kind, err[:400])
        if not said and usage and usage.get("result"): yield ChatChunk(delta=usage["result"])
        yield ChatChunk(done=True, prompt_tokens=(usage or {}).get("prompt_tokens"), completion_tokens=(usage or {}).get("completion_tokens"))

    async def aclose(self): pass


async def _spawn(argv: list, stdin_text: str, cwd: Path):
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + str(Path.home() / ".local/bin"), "HOME": str(Path.home()),
           "LANG": "en_US.UTF-8", "NO_COLOR": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=16 * 2**20)
    proc.stdin.write(stdin_text.encode()); await proc.stdin.drain(); proc.stdin.close()
    try:
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), TIMEOUT)
            if not line: break
            yield line.decode("utf-8", "replace")
        await asyncio.wait_for(proc.wait(), 30)
        if proc.returncode:
            err = (await proc.stderr.read())[-600:].decode("utf-8", "replace")
            yield json.dumps({"type": "result", "is_error": True, "result": err.strip() or f"exited with code {proc.returncode}"})
    finally:
        if proc.returncode is None:
            try: os.killpg(proc.pid, 9)
            except ProcessLookupError: pass


async def status(cli: str) -> dict:
    """Installed? Logged in? (runs the CLI's own status command; never reads its credential files)."""
    b = find_binary(CLIS[cli]["binary"])
    if not b: return {"id": cli, "key": key_for(cli), "label": CLIS[cli]["label"], "installed": False, "logged_in": False, "detail": "Not installed"}
    try:
        p = await asyncio.create_subprocess_exec(b, *CLIS[cli]["status"], stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                 env={"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(Path.home())})
        out = (await asyncio.wait_for(p.communicate(), 15))[0].decode("utf-8", "replace")
    except (OSError, asyncio.TimeoutError):
        return {"id": cli, "key": key_for(cli), "label": CLIS[cli]["label"], "installed": True, "logged_in": None, "detail": "Could not check the login"}
    if cli == "claude":
        try: logged = bool(json.loads(out).get("loggedIn"))
        except ValueError: logged = "logged in" in out.lower()
    else:
        logged = "logged in" in out.lower() and "not logged in" not in out.lower()
    return {"id": cli, "key": key_for(cli), "label": CLIS[cli]["label"], "installed": True, "logged_in": logged, "path": b,
            "detail": "Signed in" if logged else f"Not signed in: run `{CLIS[cli]['binary']} {'login' if cli == 'codex' else 'auth login'}` in Terminal"}
