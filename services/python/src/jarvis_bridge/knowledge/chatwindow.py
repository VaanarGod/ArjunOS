# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Conversation windows: the unit of analysis for chat sources.

Ported from Sentient OS `Sources/ChatWindowing.swift`. A window is a time-ordered slice of ONE chat sized by a UTF-8 BYTE budget (a byte-level
tokenizer emits at most one token per byte, so bytes are a hard upper bound on tokens even for emoji and CJK). One message is capped in length so a
pasted essay cannot dominate a window. `format_window` frames a slice for the model with the chat name, DM vs group, and the "you ("Me") sent N of M
messages" line that the group prompt relies on.

Changed for ArjunOS: the window budget is smaller (default 5,000 bytes, about 2k tokens) because local Ollama models often run an 8k context; both
the budget and the context size are parameters on ChatLimits. The hard clamp is derived from the context size: instructions are at the START of the
prompt and an Ollama server silently drops the start when a prompt is too long, so the conversation must never be allowed to overflow.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


@dataclass(frozen=True)
class ChatLimits:
    lookback_days: int = 90
    max_messages: int = 100_000          # newest-first cap, summed across the connector's chats
    max_window_bytes: int = 5_000
    max_message_chars: int = 1_000
    num_ctx: int = 8_192
    prompt_overhead_tokens: int = 1_900  # the chat prompt template (the group prompt is the long one)
    reply_tokens: int = 800

    @property
    def max_conversation_bytes(self) -> int:
        return max(1_500, self.num_ctx - self.prompt_overhead_tokens - self.reply_tokens)


@dataclass
class ChatMessage:
    id: int                  # source row id: stable window ids
    date: datetime
    sender: str              # "Me" for the user, else a resolved contact name or a clean handle
    is_from_me: bool
    text: str


@dataclass
class ChatInfo:
    id: str                  # stable opt-in key (iMessage chat GUID)
    name: str
    is_group: bool
    message_count: int
    last_active: datetime
    is_saved: bool = True    # DM partner resolves to a contact (or the chat has a real display name)


def msg_bytes(m: ChatMessage) -> int:
    return len(m.text.encode("utf-8")) + 28          # + date/sender label overhead


def windows(msgs: list, limits: ChatLimits = ChatLimits()) -> list:
    """Greedy byte-budget batching of one chat's time-ordered messages."""
    out, cur, used = [], [], 0
    for m in msgs:
        b = msg_bytes(m)
        if cur and used + b > limits.max_window_bytes:
            out.append(cur); cur, used = [], 0
        cur.append(m); used += b
    if cur: out.append(cur)
    return out


def date_string(d: datetime) -> str:
    h = d.hour % 12 or 12
    return f"{_MONTHS[d.month - 1]} {d.day}, {h}:{d.minute:02d} {'AM' if d.hour < 12 else 'PM'}"


def format_window(chat_name: str, is_group: bool, messages: list) -> str:
    mine = sum(1 for m in messages if m.is_from_me)
    out = [f'Chat: "{chat_name}" ({"group" if is_group else "direct message"})',
           f'In this slice, you ("Me") sent {mine} of {len(messages)} messages.']
    out += [f"[{date_string(m.date)}] {m.sender}: {m.text}" for m in messages]
    return "\n".join(out) + "\n"


def clamp_to_context(rendered: str, limits: ChatLimits = ChatLimits()) -> str:
    """Trim a rendered window on a message boundary so the assembled prompt can never exceed the context.
    Keeps the header and the oldest messages, drops the newest overflow, marks the cut. Near-always a no-op."""
    raw = rendered.encode("utf-8")
    if len(raw) <= limits.max_conversation_bytes: return rendered
    head = raw[: limits.max_conversation_bytes].decode("utf-8", "ignore")
    cut = head.rsplit("\n", 1)[0] if "\n" in head else head
    return cut + "\n[… conversation truncated to fit the model's context …]"


def group_name(participants: list) -> str:
    """'Alex, Sam & 2 others': a name for a group chat that has none, from its current members."""
    n = len(participants)
    if n == 0: return "Group chat"
    if n == 1: return participants[0]
    if n == 2: return f"{participants[0]} & {participants[1]}"
    return f"{participants[0]}, {participants[1]} & {n - 2} others"
