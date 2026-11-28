# SPDX-License-Identifier: Apache-2.0
# Adapted from Dodaios: dodaios/workspace/agents.py (the coding-agent registry: Claude Code, Codex, OpenCode, Cursor CLI,
# Kimi …, binaries, AGENTS.md / CLAUDE.md instruction files), dodaios/agent_chat/runner_cli/{claude,codex,opencode}.py
# (headless argv), dodaios/agentic_ide/git_ops.py (worktree per agent under <repo>/.worktrees/<branch>, listed in the local
# info/exclude; commit_all; push; create_pull_request through gh) and agentic_ide/git_changes.py (bounded git status/diff
# that degrades instead of raising). Apache-2.0, see NOTICE. Rewritten for ArjunOS.
"""Coding-agent panes. Each pane runs one coding agent on a project, in its OWN git worktree and branch, so nothing it changes
reaches your working tree until you have reviewed the diff and chose Apply (or commit and open a pull request).

Agents: Claude Code, Codex, OpenCode, Aider and Cursor CLI when installed, each can be pointed at a LOCAL model server the
bridge already found (Ollama / LM Studio / any OpenAI-compatible server on this Mac), plus a built-in ArjunOS agent that uses
a local model and the sandboxed terminal when no CLI is installed. Applying changes and pushing/opening a PR each need an
approval through PolicyEngine; pushing is flagged as external communication.
"""
from __future__ import annotations
import asyncio, json, os, re, shutil, time, uuid
from dataclasses import dataclass, field
from pathlib import Path
from ..security.policy import ActionRequest, PolicyEngine, Risk, Verdict
from ..security.redact import redact_text
from ..security.netguard import is_loopback_url

WORKTREE_DIR = ".worktrees"
MAX_PANES = 8
MAX_LOG_LINES = 4000
MAX_DIFF_CHARS = 400_000
GIT_TIMEOUT = 20.0
RUN_TIMEOUT = 1800.0
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")

AGENTS = {
    "claude": {"label": "Claude Code", "binary": "claude", "local": "anthropic", "instructions": "CLAUDE.md"},
    "codex": {"label": "Codex", "binary": "codex", "local": "oss", "instructions": "AGENTS.md"},
    "opencode": {"label": "OpenCode", "binary": "opencode", "local": "openai", "instructions": "AGENTS.md"},
    "aider": {"label": "Aider", "binary": "aider", "local": "openai", "instructions": "CONVENTIONS.md"},
    "cursor": {"label": "Cursor CLI", "binary": "cursor-agent", "aliases": ["agent"], "local": None, "instructions": "AGENTS.md"},
    "arjun": {"label": "ArjunOS agent (built in)", "binary": None, "local": "builtin", "instructions": "AGENTS.md"},
}


def find(agent: str) -> str | None:
    spec = AGENTS[agent]
    if spec["binary"] is None: return "builtin"
    home = Path.home()
    for name in [spec["binary"], *spec.get("aliases", [])]:
        for c in (shutil.which(name, path="/opt/homebrew/bin:/usr/local/bin:/usr/bin"), str(home / ".local/bin" / name), str(home / ".opencode/bin" / name)):
            if c and os.path.isfile(c) and os.access(c, os.X_OK): return c
    return None


class GitError(RuntimeError):
    pass


async def git(args: list, cwd: Path, *, timeout: float = GIT_TIMEOUT, check: bool = True, stdin: bytes | None = None, program: str = "git") -> str:
    exe = shutil.which(program, path="/opt/homebrew/bin:/usr/local/bin:/usr/bin")
    if not exe: raise GitError(f"{program} is not installed.")
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "HOME": str(Path.home()), "GIT_TERMINAL_PROMPT": "0", "LANG": "en_US.UTF-8"}
    if os.environ.get("SSH_AUTH_SOCK"): env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    proc = await asyncio.create_subprocess_exec(exe, *args, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try: out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill(); raise GitError(f"{program} {args[0]} took too long.")
    if check and proc.returncode != 0: raise GitError(redact_text(err.decode("utf-8", "replace").strip() or out.decode("utf-8", "replace").strip())[-500:])
    return out.decode("utf-8", "replace")


@dataclass
class Pane:
    id: str
    agent: str
    project: str            # the user's repository root
    worktree: str           # where the agent works
    branch: str
    base: str               # commit the branch started from
    model: str = ""         # "endpoint|model" for a local model, "" = the agent's own default
    created: float = field(default_factory=time.time)
    log: list = field(default_factory=list)
    state: str = "idle"     # idle | running | stopped | error
    session: str = ""       # agent session id when the CLI can continue one
    proc: object = None
    seq: int = 0

    def add(self, kind: str, text: str):
        self.seq += 1
        self.log.append({"seq": self.seq, "kind": kind, "text": text, "at": time.time()})
        if len(self.log) > MAX_LOG_LINES: del self.log[: len(self.log) - MAX_LOG_LINES]

    def public(self) -> dict:
        return {"id": self.id, "agent": self.agent, "label": AGENTS[self.agent]["label"], "project": self.project, "worktree": self.worktree,
                "branch": self.branch, "base": self.base, "model": self.model, "state": self.state, "created": self.created, "seq": self.seq}


def local_model_env(agent: str, ref: str, endpoints: list, pane_dir: Path) -> tuple[list, dict]:
    """(extra argv, extra env) that point an agent at a local model. endpoints: [{key, kind, base_url}]. Only loopback servers."""
    if not ref: return [], {}
    key, _, model = ref.partition("|")
    ep = next((e for e in endpoints if e["key"] == key), None)
    if ep is None or not is_loopback_url(ep["base_url"]): raise ValueError("Pick a model served on this Mac (Ollama, LM Studio or another local server).")
    base = ep["base_url"].rstrip("/")
    v1 = base if base.endswith("/v1") else base + "/v1"
    how = AGENTS[agent]["local"]
    if how == "openai" and agent == "opencode":
        cfg = {"$schema": "https://opencode.ai/config.json", "provider": {"arjun-local": {"npm": "@ai-sdk/openai-compatible", "name": "ArjunOS local",
               "options": {"baseURL": v1}, "models": {model: {"name": model}}}}, "model": f"arjun-local/{model}", "autoupdate": False, "share": "disabled"}
        p = pane_dir / "opencode.json"; p.write_text(json.dumps(cfg, indent=1)); p.chmod(0o600)
        return ["--model", f"arjun-local/{model}"], {"OPENCODE_CONFIG": str(p), "OPENCODE_DISABLE_AUTOUPDATE": "1"}
    if how == "openai" and agent == "aider":
        return ["--model", f"openai/{model}", "--openai-api-base", v1, "--openai-api-key", "local"], {}
    if how == "oss":
        if ep["kind"] != "ollama": raise ValueError("Codex can use a local model through Ollama only (codex --oss).")
        return ["--oss", "-m", model], {"CODEX_OSS_BASE_URL": v1}
    if how == "anthropic":
        if ep["kind"] != "ollama": raise ValueError("Claude Code can use a local model through Ollama's Anthropic-compatible API only.")
        return ["--model", model], {"ANTHROPIC_BASE_URL": base.removesuffix("/v1"), "ANTHROPIC_AUTH_TOKEN": "ollama", "ANTHROPIC_API_KEY": ""}
    if how == "builtin": return [], {}
    raise ValueError(f"{AGENTS[agent]['label']} can't be pointed at a local model from here.")


def agent_argv(agent: str, exe: str, prompt: str, pane: Pane, extra: list) -> tuple[list, bytes | None]:
    """Headless invocation (no interactive TUI), so the pane shows clean, live output. (argv, stdin)."""
    if agent == "claude":
        a = [exe, "--print", "--output-format", "stream-json", "--verbose", "--include-partial-messages", "--permission-mode", "acceptEdits", *extra]
        a += ["--resume", pane.session] if pane.session else ["--session-id", _new_session(pane)]
        return a + ["--", prompt], None
    if agent == "codex":
        return [exe, "exec", "--json", "--skip-git-repo-check", "-s", "workspace-write", "-c", 'approval_policy="never"', "--cd", pane.worktree, *extra, "-"], prompt.encode()
    if agent == "opencode":
        return [exe, "run", "--format", "json", *extra, *(["--continue"] if pane.session else []), "--", prompt], None
    if agent == "aider":
        return [exe, "--message", prompt, "--no-auto-commits", "--yes-always", "--no-suggest-shell-commands", "--no-check-update", "--no-pretty",
                "--no-show-model-warnings", "--restore-chat-history", *extra], None
    if agent == "cursor":
        return [exe, "-p", "--output-format", "text", *extra, prompt], None
    raise ValueError(agent)


def _new_session(p: Pane) -> str:
    p.session = str(uuid.uuid4()); return p.session


def readable(agent: str, line: str) -> tuple[str, str] | None:
    """One output line → (kind, text) for the pane, or None to hide it. kind: text | tool | info | error."""
    line = _ANSI.sub("", line).rstrip("\n")
    if not line.strip(): return None
    if agent in ("claude", "codex", "opencode") and line.lstrip().startswith("{"):
        try: o = json.loads(line)
        except ValueError: return ("text", line)
        t = o.get("type") or ""
        if agent == "claude":
            if t == "stream_event":
                ev = o.get("event") or {}
                if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta": return ("delta", ev["delta"].get("text", ""))
                if ev.get("type") == "content_block_start" and (ev.get("content_block") or {}).get("type") == "tool_use":
                    return ("tool", "▸ " + str(ev["content_block"].get("name")))
                return None
            if t == "result": return ("info", f"Done ({o.get('num_turns', '?')} turns)" if not o.get("is_error") else "Error: " + str(o.get("result"))[:400])
            return None
        if agent == "codex":
            it = o.get("item") or {}
            if t == "item.completed" and it.get("type") == "agent_message": return ("text", it.get("text", ""))
            if t == "item.started" and it.get("type") == "command_execution": return ("tool", "$ " + str(it.get("command", ""))[:300])
            if t == "item.completed" and it.get("type") == "file_change": return ("tool", "✎ " + ", ".join(c.get("path", "") for c in it.get("changes") or [])[:300])
            if t == "turn.failed": return ("error", str((o.get("error") or {}).get("message") or o.get("error")))
            return None
        if agent == "opencode":
            part = o.get("part") or {}
            if t == "text" and part.get("text"): return ("text", part["text"])
            if t in ("tool_use", "tool") and part.get("tool"): return ("tool", "▸ " + str(part.get("tool")))
            if t == "error": return ("error", str(o.get("error"))[:400])
            return None
    return ("text", line)


class CodingPanes:
    def __init__(self, root: Path, policy: PolicyEngine, audit, *, endpoints, builtin=None, spawn=None):
        """endpoints: () -> [{key, kind, base_url}] (validated engines). builtin: async (pane, prompt, emit) -> None (the ArjunOS agent)."""
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.policy, self.audit, self.endpoints, self.builtin = policy, audit, endpoints, builtin
        self.panes: dict[str, Pane] = {}
        self._spawn = spawn or _spawn
        for t in ("coding:apply", "coding:push", "coding:pull_request"): policy.register_tool(t, Risk.APPROVAL_REQUIRED)
        self._restore()

    # ---- persistence of pane metadata (logs stay in memory) ----
    def _meta(self) -> Path: return self.root / "panes.json"

    def _save(self):
        rows = [{k: v for k, v in p.public().items() if k in ("id", "agent", "project", "worktree", "branch", "base", "model", "created")} | {"session": p.session}
                for p in self.panes.values()]
        self._meta().write_text(json.dumps(rows, indent=1))

    def _restore(self):
        try: rows = json.loads(self._meta().read_text())
        except (OSError, ValueError): rows = []
        for r in rows:
            if Path(r.get("worktree", "")).is_dir() and r.get("agent") in AGENTS:
                self.panes[r["id"]] = Pane(r["id"], r["agent"], r["project"], r["worktree"], r["branch"], r["base"], r.get("model", ""), r.get("created", time.time()),
                                           session=r.get("session", ""))

    # ---- agents ----
    def agents(self) -> list:
        return [{"id": a, "label": s["label"], "installed": bool(find(a)), "path": find(a) if a != "arjun" else None,
                 "local_models": s["local"] is not None} for a, s in AGENTS.items()]

    # ---- panes ----
    async def open(self, project: str, agent: str, model: str = "") -> dict:
        if agent not in AGENTS: raise ValueError("unknown agent")
        if not find(agent): raise ValueError(f"{AGENTS[agent]['label']} is not installed.")
        if len(self.panes) >= MAX_PANES: raise ValueError(f"At most {MAX_PANES} panes; close one first.")
        folder = Path(project).expanduser()
        if not folder.is_absolute() or not folder.is_dir(): raise ValueError("Choose an existing project folder.")
        try: root = Path((await git(["rev-parse", "--show-toplevel"], folder)).strip())
        except GitError: raise ValueError("The folder is not a Git repository. Use “Start Git here” first, so every change can be reviewed before it lands.")
        try: base = (await git(["rev-parse", "HEAD"], root)).strip()
        except GitError: raise ValueError("The repository has no commits yet. Make a first commit, then open a pane.")
        pid = uuid.uuid4().hex[:8]
        branch = f"arjun/{agent}-{pid}"
        wt = root / WORKTREE_DIR / branch.replace("/", "-")
        await git(["worktree", "add", "-b", branch, str(wt), base], root)
        await self._exclude(root)
        if model: local_model_env(agent, model, self.endpoints(), self.root)          # validate now, not at the first prompt
        p = Pane(pid, agent, str(root), str(wt), branch, base, model)
        self.panes[pid] = p; self._save()
        p.add("info", f"{AGENTS[agent]['label']} works on branch {branch} in its own copy of the project. Your files change only when you Apply.")
        self.audit.record(actor="user", decision="coding_pane_opened", detail={"agent": agent, "local_model": bool(model)})
        return p.public()

    async def _exclude(self, root: Path):
        try:
            ex = Path((await git(["rev-parse", "--path-format=absolute", "--git-path", "info/exclude"], root)).strip())
            line = f"/{WORKTREE_DIR}/"
            cur = ex.read_text() if ex.exists() else ""
            if line not in cur.splitlines():
                ex.parent.mkdir(parents=True, exist_ok=True); ex.write_text(cur + ("" if not cur or cur.endswith("\n") else "\n") + line + "\n")
        except (GitError, OSError): pass

    def get(self, pid: str) -> Pane:
        p = self.panes.get(pid)
        if p is None: raise KeyError(pid)
        return p

    async def init_git(self, folder: str) -> dict:
        f = Path(folder).expanduser()
        if not f.is_dir(): raise ValueError("Choose an existing folder.")
        await git(["init"], f); await git(["add", "-A"], f)
        await git(["-c", "user.name=ArjunOS", "-c", "user.email=arjunos@localhost", "commit", "--allow-empty", "-m", "Initial commit (before coding agents)"], f)
        return {"ok": True}

    async def send(self, pid: str, prompt: str) -> dict:
        p = self.get(pid)
        if p.state == "running": raise ValueError("This agent is still working. Wait, or stop it.")
        prompt = (prompt or "").strip()
        if not prompt: raise ValueError("Write what the agent should do.")
        p.add("user", prompt); p.state = "running"
        asyncio.get_running_loop().create_task(self._run(p, prompt))
        return p.public()

    async def _run(self, p: Pane, prompt: str):
        try:
            if p.agent == "arjun":
                if self.builtin is None: raise RuntimeError("The built-in agent needs a local model.")
                await self.builtin(p, prompt, lambda kind, text: p.add(kind, text))
            else:
                exe = find(p.agent)
                (self.root / p.id).mkdir(exist_ok=True)
                extra, env = local_model_env(p.agent, p.model, self.endpoints(), self.root / p.id) if p.model else ([], {})
                argv, stdin = agent_argv(p.agent, exe, prompt, p, extra)
                buf = ""
                async for line in self._spawn(argv, Path(p.worktree), env, stdin, p):
                    r = readable(p.agent, line)
                    if r is None: continue
                    kind, text = r
                    if kind == "delta":
                        buf += text
                        while "\n" in buf:
                            a, buf = buf.split("\n", 1); p.add("text", a)
                        continue
                    if buf: p.add("text", buf); buf = ""
                    p.add(kind, redact_text(text))
                if buf: p.add("text", buf)
                if p.agent == "opencode": p.session = "continue"
                self._save()
            p.state = "idle"
        except Exception as e:
            p.add("error", redact_text(str(e))[:500]); p.state = "error"
        finally:
            p.proc = None

    def stop(self, pid: str) -> dict:
        p = self.get(pid)
        proc = p.proc
        if proc is not None and getattr(proc, "returncode", 0) is None:
            try: os.killpg(proc.pid, 15)
            except (ProcessLookupError, PermissionError): pass
        p.state = "stopped"; p.add("info", "Stopped."); return p.public()

    def log(self, pid: str, since: int = 0) -> dict:
        p = self.get(pid)
        return {"pane": p.public(), "lines": [l for l in p.log if l["seq"] > since]}

    async def close(self, pid: str, *, delete_branch: bool = False) -> dict:
        p = self.get(pid)
        self.stop(pid)
        root = Path(p.project)
        try: await git(["worktree", "remove", "--force", p.worktree], root)
        except GitError: shutil.rmtree(p.worktree, ignore_errors=True)
        if delete_branch:
            try: await git(["branch", "-D", p.branch], root)
            except GitError: pass
        self.panes.pop(pid, None); self._save()
        return {"closed": pid}

    # ---- review: status, diff, editor ----
    async def status(self, pid: str) -> dict:
        p = self.get(pid)
        out = await git(["--no-optional-locks", "status", "--porcelain=v1", "-uall"], Path(p.worktree))
        files = []
        for line in out.splitlines()[:500]:
            code, path = line[:2], line[3:]
            st = "untracked" if code == "??" else "deleted" if "D" in code else "added" if "A" in code else "modified"
            files.append({"path": path.strip('"'), "status": st})
        commits = (await git(["log", "--oneline", f"{p.base}..HEAD"], Path(p.worktree), check=False)).splitlines()[:50]
        return {"pane": p.public(), "files": files, "commits": commits}

    async def diff(self, pid: str, path: str | None = None) -> dict:
        p = self.get(pid)
        wt = Path(p.worktree)
        await git(["add", "-A", "--intent-to-add"], wt, check=False)            # untracked files show up in the diff
        args = ["-c", "diff.autoRefreshIndex=false", "diff", "--no-color", "--no-ext-diff", p.base]
        if path: args += ["--", self._rel(p, path)]
        text = await git(args, wt)
        return {"diff": text[:MAX_DIFF_CHARS], "truncated": len(text) > MAX_DIFF_CHARS}

    def _rel(self, p: Pane, path: str) -> str:
        full = (Path(p.worktree) / path).resolve()
        if not full.is_relative_to(Path(p.worktree).resolve()) or ".git" in full.parts: raise ValueError("That path is outside the pane's project copy.")
        return str(full.relative_to(Path(p.worktree).resolve()))

    def read_file(self, pid: str, path: str) -> dict:
        p = self.get(pid); rel = self._rel(p, path); f = Path(p.worktree) / rel
        if not f.is_file() or f.stat().st_size > 2 * 2**20: raise ValueError("Only text files up to 2 MB can be opened.")
        return {"path": rel, "content": f.read_text(encoding="utf-8", errors="replace")}

    def write_file(self, pid: str, path: str, content: str) -> dict:
        p = self.get(pid); rel = self._rel(p, path); f = Path(p.worktree) / rel
        f.parent.mkdir(parents=True, exist_ok=True); f.write_text(content, encoding="utf-8")
        return {"path": rel, "saved": True}

    async def commit(self, pid: str, message: str) -> dict:
        p = self.get(pid); wt = Path(p.worktree)
        msg = (message or "").strip()[:2000] or f"Changes by {AGENTS[p.agent]['label']}"
        await git(["add", "-A"], wt)
        if not (await git(["diff", "--cached", "--name-only"], wt)).strip(): raise ValueError("There is nothing to commit.")
        await git(["-c", "user.name=ArjunOS", "-c", "user.email=arjunos@localhost", "commit", "-m", msg], wt)
        return await self.status(pid)

    # ---- landing changes (each needs an approval) ----
    def _gate(self, tool: str, p: Pane, args: dict, approval_id: str | None, flags=frozenset()):
        req = ActionRequest(actor="user", agent_id="coding", tool_id=tool, target=p.project, args={"pane": p.id, **args}, flags=frozenset(flags))
        d = self.policy.authorize(req, approval_id=approval_id)
        if d.verdict is Verdict.NEEDS_APPROVAL: return {"approval_id": d.approval_id, "needs_approval": True}
        if not d.allowed: raise PermissionError(d.reason)
        return None

    async def apply(self, pid: str, approval_id: str | None = None) -> dict:
        """Copies the pane's changes (committed and not) into your working tree as uncommitted changes."""
        p = self.get(pid)
        patch = (await self.diff(pid))["diff"]
        if not patch.strip(): raise ValueError("The agent has not changed anything.")
        gate = self._gate("coding:apply", p, {"patch_sha": __import__("hashlib").sha256(patch.encode()).hexdigest()}, approval_id)
        if gate: return gate
        await git(["apply", "--3way", "--whitespace=nowarn", "-"], Path(p.project), stdin=patch.encode())
        self.audit.record(actor="user", decision="coding_changes_applied", detail={"agent": p.agent, "chars": len(patch)})
        return {"applied": True}

    async def push(self, pid: str, approval_id: str | None = None, *, pull_request: bool = False, title: str = "", body: str = "") -> dict:
        p = self.get(pid); wt = Path(p.worktree)
        remote = (await git(["remote"], wt, check=False)).split()
        if "origin" not in remote: raise ValueError("This repository has no 'origin' remote to push to.")
        tool = "coding:pull_request" if pull_request else "coding:push"
        gate = self._gate(tool, p, {"branch": p.branch, "title": title[:200]}, approval_id, flags={"external_communication", "publish"})
        if gate: return gate
        await git(["push", "-u", "origin", p.branch], wt, timeout=120)
        out = {"pushed": p.branch}
        if pull_request:
            if not shutil.which("gh", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin"): raise ValueError("Install the GitHub CLI (gh) to open pull requests.")
            url = await git(["pr", "create", "--head", p.branch, "--title", title or f"Changes from {AGENTS[p.agent]['label']}", "--body", body or "Opened from ArjunOS."],
                            wt, timeout=120, program="gh")
            out["pull_request"] = url.strip().splitlines()[-1] if url.strip() else ""
        self.audit.record(actor="user", decision="coding_pushed", detail={"agent": p.agent, "pull_request": pull_request})
        return out


async def _spawn(argv: list, cwd: Path, extra_env: dict, stdin: bytes | None, pane: Pane):
    env = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + str(Path.home() / ".local/bin"), "HOME": str(Path.home()), "LANG": "en_US.UTF-8",
           "TERM": "dumb", "NO_COLOR": "1", "CI": "1", **extra_env}
    proc = await asyncio.create_subprocess_exec(*argv, cwd=str(cwd), env=env, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, start_new_session=True, limit=16 * 2**20)
    pane.proc = proc
    if stdin is not None:
        proc.stdin.write(stdin); await proc.stdin.drain(); proc.stdin.close()
    deadline = time.monotonic() + RUN_TIMEOUT
    try:
        while True:
            line = await asyncio.wait_for(proc.stdout.readline(), max(1.0, deadline - time.monotonic()))
            if not line: break
            yield line.decode("utf-8", "replace")
        await proc.wait()
        if proc.returncode not in (0, None, -15): yield f"[exited with code {proc.returncode}]"
    finally:
        if proc.returncode is None:
            try: os.killpg(proc.pid, 9)
            except ProcessLookupError: pass
