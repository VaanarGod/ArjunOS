# SPDX-License-Identifier: MIT
# Adapted from Hermes Agent tools/environments/docker.py (_BASE_SECURITY_ARGS: --cap-drop ALL, size-limited nosuid tmpfs,
# no-new-privileges, pids/cpu/memory limits, --network none, --user uid:gid for bind-mount ownership) and
# tools/environments/ssh.py (BatchMode=yes, StrictHostKeyChecking=accept-new, ConnectTimeout=10, ControlMaster reuse).
# Copyright (c) 2025 Nous Research. Rewritten as a one-command-per-call runner with ArjunOS's parsing, approvals and audit.
"""Execution backends for the terminal tool: Docker and SSH, besides the default local Seatbelt sandbox. Off by default.

The same rules hold on every backend: the command is parsed into an argument list (no pipes, redirects, `&&`, `$VARS`),
deleting and administrator programs are refused by name, the user approves EVERY command, and output is fenced as
untrusted. Docker runs with no network by default, all capabilities dropped and only the workspace folder mounted.
SSH uses your own SSH keys/agent (ArjunOS never stores SSH passwords) and stays inside one remote folder.
"""
from __future__ import annotations
import asyncio, os, re, shlex, shutil, time
from pathlib import Path
from typing import Callable
from ..security.policy import ActionRequest, PolicyEngine, Risk, Verdict
from ..security.redact import redact_text
from ..security.untrusted import wrap_untrusted
from ..tools.sandbox import CommandRejected, _NEVER, parse_command
from .jsonstore import JsonFile

EXTRA_ALLOWED = ("ls", "cat", "pwd", "echo", "mkdir", "touch", "head", "tail", "wc", "grep", "find", "sort", "uniq", "diff", "cp", "mv",
                 "python3", "python", "node", "npm", "pip", "git", "make", "go", "cargo", "rustc", "gcc", "uname", "env", "which", "date", "tree", "sed", "awk")
TIMEOUT = 120.0
OUTPUT_CAP = 64 * 1024
_TARGET = re.compile(r"^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9.-]{1,253}$|^[A-Za-z0-9.-]{1,253}$")
_IMAGE = re.compile(r"^[a-z0-9][a-z0-9._/-]{0,200}(:[A-Za-z0-9._-]{1,128})?(@sha256:[0-9a-f]{64})?$")
DEFAULTS = {"backend": "local", "docker_image": "python:3.12-slim", "docker_network": False, "docker_memory_mb": 1024,
            "ssh_target": "", "ssh_port": 22, "ssh_dir": "~/arjunos-work"}


class BackendSettings:
    def __init__(self, root: Path):
        self.file = JsonFile(Path(root) / "exec_backends.json", {})

    def value(self) -> dict:
        return {**DEFAULTS, **{k: v for k, v in self.file.read().items() if k in DEFAULTS}}

    def update(self, **ch) -> dict:
        cur = self.value()
        for k, v in ch.items():
            if v is None or k not in DEFAULTS: continue
            cur[k] = v
        if cur["backend"] not in ("local", "docker", "ssh"): raise ValueError("backend must be local, docker or ssh")
        if not _IMAGE.fullmatch(str(cur["docker_image"])): raise ValueError("That doesn't look like a Docker image name (for example python:3.12-slim).")
        if cur["ssh_target"] and not _TARGET.fullmatch(str(cur["ssh_target"])): raise ValueError("Write the SSH target as user@host.")
        if not (1 <= int(cur["ssh_port"]) <= 65535): raise ValueError("SSH port must be 1–65535.")
        if not re.fullmatch(r"[~A-Za-z0-9._/-]{1,200}", str(cur["ssh_dir"])) or ".." in str(cur["ssh_dir"]): raise ValueError("Pick a simple remote folder like ~/arjunos-work.")
        cur["docker_memory_mb"] = max(128, min(16384, int(cur["docker_memory_mb"])))
        cur["docker_network"] = bool(cur["docker_network"])
        if cur["backend"] == "ssh" and not cur["ssh_target"]: raise ValueError("Set the SSH target first.")
        self.file.write(cur); return cur


def validate(argv: list, *, remote: bool) -> list:
    name = argv[0]
    if "/" in name: raise CommandRejected("write the program name only, not a path")
    if name in _NEVER: raise CommandRejected(_NEVER[name] + ". Do not try another way to do it")
    if name not in EXTRA_ALLOWED: raise CommandRejected(f"{name!r} is not allowed here. Allowed: {', '.join(EXTRA_ALLOWED)}")
    for a in argv[1:]:
        if a.startswith("-"): continue
        if a.startswith(("/", "~")) or ".." in Path(a).parts: raise CommandRejected(f"{a!r}: use paths inside the working folder only")
    return argv


def docker_argv(cfg: dict, workspace: Path, argv: list) -> list:
    args = ["docker", "run", "--rm", "-i", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "256",
            "--memory", f"{cfg['docker_memory_mb']}m", "--cpus", "2", "--read-only",
            "--tmpfs", "/tmp:rw,nosuid,size=512m", "--tmpfs", "/var/tmp:rw,noexec,nosuid,size=256m",
            "-v", f"{workspace}:/workspace:rw", "-w", "/workspace", "-e", "HOME=/tmp"]
    if hasattr(os, "getuid"): args += ["--user", f"{os.getuid()}:{os.getgid()}"]
    if not cfg["docker_network"]: args.append("--network=none")
    return args + [cfg["docker_image"], *argv]


def ssh_argv(cfg: dict, argv: list, control_dir: Path) -> list:
    remote_dir = cfg["ssh_dir"]
    rd = ("~/" + shlex.quote(remote_dir[2:])) if remote_dir.startswith("~/") else shlex.quote(remote_dir)
    cmd = f"mkdir -p {rd} && cd {rd} && " + " ".join(shlex.quote(a) for a in argv)
    return ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=10",
            "-o", f"ControlPath={control_dir}/%C", "-o", "ControlMaster=auto", "-o", "ControlPersist=300",
            "-p", str(int(cfg["ssh_port"])), "-T", "--", cfg["ssh_target"], cmd]


class BackendShellRunner:
    """Same interface as tools.shell.ShellRunner (describe/run/run_user) for the Docker and SSH backends."""
    APPROVAL_WAIT = 300.0

    def __init__(self, settings: BackendSettings, workspace: Path, policy: PolicyEngine, audit, state_dir: Path, runner=None):
        self.settings, self.workspace, self.policy, self.audit = settings, Path(workspace), policy, audit
        self.control = Path(state_dir) / "ssh"; self.control.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._run = runner or _exec
        for b in ("docker", "ssh"): policy.register_tool(f"shell:{b}", Risk.APPROVAL_REQUIRED)

    @property
    def kind(self) -> str: return self.settings.value()["backend"]

    def describe(self) -> str:
        cfg = self.settings.value()
        where = (f"inside a Docker container ({cfg['docker_image']}, {'with' if cfg['docker_network'] else 'no'} network, only the workspace folder at /workspace)"
                 if cfg["backend"] == "docker" else f"on the remote computer {cfg['ssh_target']} in {cfg['ssh_dir']}")
        return (f"Commands run {where}. Allowed programs: {', '.join(EXTRA_ALLOWED)}. Run ONE command per call: no pipes, redirects, &&, ; or $VARIABLES. "
                "Use paths inside the working folder only. No deleting files, no sudo. The user approves every command.")

    def argv_for(self, argv: list) -> list:
        cfg = self.settings.value()
        if cfg["backend"] == "docker": return docker_argv(cfg, self.workspace, argv)
        if cfg["backend"] == "ssh": return ssh_argv(cfg, argv, self.control)
        raise CommandRejected("the local sandbox is selected")

    async def run(self, command: str, emit: Callable[[dict], None], tid: int = 0) -> str:
        command = (command or "").strip()
        shown = {"command": command, "backend": self.kind}
        base = {"id": tid, "name": "shell", "args": shown}
        try: argv = validate(parse_command(command), remote=self.kind == "ssh")
        except CommandRejected as e:
            emit({"tool": {**base, "status": "error", "error": str(e)}}); return f"Blocked: {e}. Do not retry this command."
        tool_id = f"shell:{self.kind}"
        req = ActionRequest(actor="agent", agent_id="jarvis", tool_id=tool_id, target=redact_text(" ".join(argv))[:200], args=shown,
                            flags=frozenset({"external_communication"}) if self.kind == "ssh" else frozenset())
        d = self.policy.authorize(req)
        if d.verdict is Verdict.NEEDS_APPROVAL:
            emit({"approval": {"id": d.approval_id, "tool": "shell", "args": shown}}); emit({"tool": {**base, "status": "waiting_approval"}})
            deadline = time.monotonic() + self.APPROVAL_WAIT
            while time.monotonic() < deadline and self.policy.approval_status(d.approval_id) == "pending": await asyncio.sleep(0.1)
            if self.policy.approval_status(d.approval_id) != "approved":
                emit({"tool": {**base, "status": "error", "error": "not approved"}}); return "The user did not approve this command. Do not retry."
            d = self.policy.authorize(req, approval_id=d.approval_id)
        if not d.allowed:
            emit({"tool": {**base, "status": "error", "error": d.reason}}); return f"Blocked by policy: {d.reason}."
        emit({"tool": {**base, "status": "running"}})
        code, out, timed_out = await self._run(self.argv_for(argv))
        text = redact_text(out)[:OUTPUT_CAP] + ("\n[stopped: ran too long]" if timed_out else "")
        self.audit.record(actor="agent", agent_id="jarvis", tool_id=tool_id, decision="allow", outcome="ok" if code == 0 else "error",
                          detail={"program": argv[0], "exit_code": code, "timed_out": timed_out})
        emit({"tool": {**base, "status": "done" if code == 0 else "error", "exit_code": code, "output": text[:6000]}})
        return wrap_untrusted(f"shell ({self.kind})", f"exit code: {code}\n{text}")

    async def check(self) -> dict:
        """Settings → Terminal: is the backend reachable? (docker version / ssh true)"""
        cfg = self.settings.value()
        if cfg["backend"] == "docker":
            if not shutil.which("docker") and not os.path.exists("/usr/local/bin/docker"): return {"ok": False, "detail": "Docker is not installed."}
            code, out, _ = await self._run(["docker", "version", "--format", "{{.Server.Version}}"])
            return {"ok": code == 0, "detail": ("Docker " + out.strip()) if code == 0 else "Docker is installed but not running: " + out.strip()[-200:]}
        if cfg["backend"] == "ssh":
            code, out, _ = await self._run(ssh_argv(cfg, ["echo", "ok"], self.control))
            return {"ok": code == 0, "detail": "Connected." if code == 0 else "SSH failed (keys must be set up for BatchMode): " + out.strip()[-300:]}
        return {"ok": True, "detail": "Local sandbox."}


async def _exec(argv: list) -> tuple:
    exe = shutil.which(argv[0]) or (f"/usr/local/bin/{argv[0]}" if os.path.exists(f"/usr/local/bin/{argv[0]}") else argv[0])
    env = {"PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin", "HOME": os.path.expanduser("~"), "LANG": "en_US.UTF-8"}
    if os.environ.get("SSH_AUTH_SOCK"): env["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    if os.environ.get("DOCKER_HOST"): env["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
    try:
        proc = await asyncio.create_subprocess_exec(exe, *argv[1:], env=env, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        return None, str(e), False
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT); return proc.returncode, out[:OUTPUT_CAP].decode("utf-8", "replace"), False
    except asyncio.TimeoutError:
        try: os.killpg(proc.pid, 9)
        except ProcessLookupError: pass
        return None, "", True
