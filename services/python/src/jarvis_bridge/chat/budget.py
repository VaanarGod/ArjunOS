"""Context-window awareness: fit what the model is given (files, page, notes, history) into the window the model actually has.

A local model with a 4,096-token window silently drops the START of a longer prompt, which is where the instructions are. So:
  * the window is the model's own context length (Ollama /api/show), capped by `context_max_tokens` (bigger windows cost memory);
    for Ollama that cap is also sent as `num_ctx`, because Ollama otherwise runs every model with a small default window;
  * room for the answer and for the instructions is reserved first; what is left is shared between the sources that are actually present,
    never more than the user's own settings allow (the settings are the ceiling, the window is the floor);
  * when even the conversation history does not fit, the oldest turns are left out (the system message and the latest question never are).
Character counts are converted with a deliberately low 3.2 characters per token, so the estimate errs on the side of fitting.
"""
from __future__ import annotations
from dataclasses import dataclass, field

CHARS_PER_TOKEN = 3.2
REPLY_TOKENS = 1500              # kept free for the answer
OVERHEAD_TOKENS = 1400           # instructions, tool descriptions, profile, memory notes
SHARES = {"files": 0.5, "page": 0.4, "vault": 0.15, "knowledge": 0.15}
FLOORS = {"files": 1000, "page": 1000, "vault": 600, "knowledge": 600}
HISTORY_SHARE = 0.35             # at most this part of the room goes to earlier turns when sources need space too


@dataclass
class Budget:
    window: int | None                     # tokens the model will really get (None = unknown: nothing is changed)
    num_ctx: int | None                    # what to ask Ollama for (None = leave the engine's default)
    chars: dict = field(default_factory=dict)        # source -> characters it may use
    reduced: dict = field(default_factory=dict)      # source -> (configured, used) for every budget that was lowered
    history_limit: int | None = None       # characters of earlier conversation that fit (None = no limit)

    def notice(self) -> str | None:
        if not self.reduced or not self.window: return None
        names = {"files": "attached files", "page": "the open page", "vault": "vault notes", "knowledge": "knowledge-base notes"}
        parts = [f"{names[k]} ({b:,} instead of {a:,} characters)" for k, (a, b) in self.reduced.items()]
        return f"This model's context window is {self.window:,} tokens, so I used less of " + ", ".join(parts) + ". A model with a larger window can read more."

    def as_event(self) -> dict:
        return {"window": self.window, "num_ctx": self.num_ctx, "chars": self.chars, "reduced": {k: list(v) for k, v in self.reduced.items()},
                "history_limit": self.history_limit}


IMAGE_TOKENS = 1500              # a picture, as a vision model counts it (generous)
MIN_NUM_CTX = 8192               # the smallest window asked for; the same size the knowledge and computer jobs use


def fit_num_ctx(messages, cap: int, tools=None, floor: int = MIN_NUM_CTX) -> int:
    """The Ollama window for this prompt: the smallest of 8K, 16K, 32K … that holds it plus the answer, never more than `cap`.
    Asking for the whole cap on every turn costs memory and load time (gemma3:4b at 131K: +1 GB and +1.9 s per load), and a
    window that differs from the other jobs' makes Ollama reload the model. Sizes double, so a growing chat changes size rarely."""
    chars, images = 0, 0
    for m in messages:
        chars += len(getattr(m, "content", "") or "")
        images += len(getattr(m, "images_b64", ()) or ())
        for a in getattr(m, "attachments", ()) or ():
            if isinstance(a, dict):
                chars += len(str(a.get("text") or ""))
                images += 1 if a.get("image_b64") else 0
                images += len(a.get("page_images") or ())
        for c in getattr(m, "tool_calls", ()) or (): chars += len(str(c))
    if tools: chars += len(str(tools))
    need = int(chars / CHARS_PER_TOKEN) + images * IMAGE_TOKENS + REPLY_TOKENS + OVERHEAD_TOKENS
    n = min(int(floor), int(cap))
    while n < need and n < cap: n *= 2
    return min(n, int(cap))


def effective_window(context_length: int | None, cap: int, *, engine_sets_window: bool) -> tuple[int | None, int | None]:
    """(window used for planning, num_ctx to send). Unknown length: (None, None) for servers that size the window themselves;
    for Ollama an unknown length still gets the cap as num_ctx (better than its small default)."""
    if context_length and context_length > 0:
        w = min(int(context_length), int(cap))
        return w, (w if engine_sets_window else None)
    if engine_sets_window: return int(cap), int(cap)
    return None, None


def plan(configured: dict, *, window: int | None, num_ctx: int | None, history_chars: int, present: set, fixed_chars: int = 0) -> Budget:
    """configured: source -> the user's character setting. present: the sources that will actually be used for this message.
    fixed_chars: text that is always sent first (the system prompt, project context files, learned profile); it is taken off the room."""
    if not window: return Budget(None, num_ctx, dict(configured))
    room = max(0, int((window - REPLY_TOKENS - OVERHEAD_TOKENS) * CHARS_PER_TOKEN) - max(0, int(fixed_chars)))
    want = {k: v for k, v in configured.items() if k in present}
    asked = sum(want.values())
    if history_chars + asked <= room: return Budget(window, num_ctx, dict(configured))
    hist_allow = max(int(room * HISTORY_SHARE), room - asked) if want else room       # earlier turns may use what the sources leave, at least a share
    sources_room = room - min(history_chars, hist_allow)
    chars, reduced = dict(configured), {}
    if want and asked > sources_room:
        total_share = sum(SHARES[k] for k in want)
        for k, v in want.items():
            cap = max(FLOORS[k], int(sources_room * SHARES[k] / total_share))
            if cap < v: chars[k] = cap; reduced[k] = (v, cap)
    return Budget(window, num_ctx, chars, reduced, hist_allow if history_chars > hist_allow else None)


def trim_history(messages: list, limit: int | None) -> tuple[list, int]:
    """Drop the oldest turns until the earlier conversation fits `limit` characters. Keeps system messages and the last user turn
    (and everything after it). Returns (messages, how many were left out)."""
    if limit is None: return messages, 0
    last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=len(messages) - 1)
    head = [m for m in messages[:last_user] if m.role == "system"]
    tail = messages[last_user:]
    older = [m for m in messages[:last_user] if m.role != "system"]
    size = sum(len(m.content) for m in older)
    dropped = 0
    while older and size > limit:
        size -= len(older.pop(0).content); dropped += 1
    while older and older[0].role in ("assistant", "tool"): size -= len(older.pop(0).content); dropped += 1     # never start on an answer
    return head + older + tail, dropped
