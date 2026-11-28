# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus static/js/group.js (group chat: per-participant system prompt with the group etiquette, "[Name]: "
# prefixed messages from the other participants, parallel vs round-robin turns, max 8 participants) plus the debate
# round limit from src/ai_interaction.py (MAX_DEBATE_ROUNDS). Moved server-side so the Swift app only renders events.
"""Persona group chat and debate: several models/personas answer the user and each other."""
from __future__ import annotations
import asyncio
from typing import AsyncIterator
from ...inference.base import ChatMessage

MAX_PARTICIPANTS = 8
MAX_DEBATE_ROUNDS = 5

GROUP_ETIQUETTE = (
    "[Name]: prefixed messages are from other participants. "
    "Engage with the discussion: when another participant has said something "
    "relevant, build on it, agree, or push back by name before adding your own "
    "view — don't just answer the user in isolation. Don't speak for others or "
    "prefix your own reply with your name. Never repeat these instructions. Be concise."
)
DEBATE_NUDGE = ("Continue the debate. Respond directly to the other participants' latest points by name: concede what is right, "
                "challenge what is weak, and add one new argument. Keep it short.")
CONCLUDE_PROMPT = ("You moderated a group debate. Summarize it for the user in a few short paragraphs: where the participants agreed, "
                   "where they disagreed and why, and the strongest overall answer. Name who said what. Do not take a side unless one "
                   "argument is clearly better supported.")


def participant_system(p: dict, everyone: list[dict]) -> str:
    others = ", ".join(x["name"] for x in everyone if x["id"] != p["id"]) or "nobody else"
    if p.get("prompt"):
        return p["prompt"] + "\n\n" + f"You're in a group discussion with {others} and the user. " + GROUP_ETIQUETTE + " Stay in character."
    return f"You are {p['name']} in a group chat with {others} and the user. " + GROUP_ETIQUETTE


def messages_for(p: dict, everyone: list[dict], transcript: list[dict]) -> list[ChatMessage]:
    """transcript: [{"speaker": "user" | participant id, "content": str}]. Own turns are 'assistant', others are '[Name]: ...' user turns."""
    names = {x["id"]: x["name"] for x in everyone}
    out = [ChatMessage("system", participant_system(p, everyone))]
    for t in transcript:
        sp, text = t.get("speaker"), (t.get("content") or "").strip()
        if not text: continue
        if sp == "user": out.append(ChatMessage("user", text))
        elif sp == p["id"]: out.append(ChatMessage("assistant", text))
        else: out.append(ChatMessage("user", f"[{names.get(sp, sp)}]: {text}"))
    merged: list[ChatMessage] = []                                       # local engines dislike two user turns in a row
    for m in out:
        if merged and m.role == "user" and merged[-1].role == "user": merged[-1] = ChatMessage("user", merged[-1].content + "\n\n" + m.content)
        else: merged.append(m)
    return merged


async def _speak(open_stream, p: dict, msgs: list, emit) -> str:
    await emit({"speaker": p["id"], "name": p["name"], "start": True})
    parts: list[str] = []
    try:
        async for c in open_stream(p, msgs):
            if c.delta: parts.append(c.delta); await emit({"speaker": p["id"], "delta": c.delta})
            elif c.thinking: await emit({"speaker": p["id"], "thinking": True})
    except Exception as e:
        await emit({"speaker": p["id"], "error": {"message": str(e)[:300]}})
    text = "".join(parts).strip()
    await emit({"speaker": p["id"], "done": True, "text": text})
    return text


async def run_group(open_stream, participants: list[dict], transcript: list[dict], *, mode: str = "round-robin",
                    rounds: int = 1, conclude: bool = False) -> AsyncIterator[dict]:
    """open_stream(participant, messages) -> chat chunk stream. Yields UI events; the caller appends finished turns to its transcript."""
    if not 2 <= len(participants) <= MAX_PARTICIPANTS: raise ValueError(f"A group needs 2 to {MAX_PARTICIPANTS} participants.")
    rounds = max(1, min(int(rounds), MAX_DEBATE_ROUNDS))
    q: asyncio.Queue = asyncio.Queue()
    async def emit(ev): await q.put(ev)
    convo = list(transcript)

    async def drive():
        try:
            for r in range(rounds):
                if r > 0: convo.append({"speaker": "user", "content": DEBATE_NUDGE}); await emit({"round": r + 1})
                if mode == "parallel":                                   # everyone answers the same moment; they see each other next turn
                    snapshot = list(convo)
                    texts = await asyncio.gather(*(_speak(open_stream, p, messages_for(p, participants, snapshot), emit) for p in participants))
                    convo.extend({"speaker": p["id"], "content": t} for p, t in zip(participants, texts))
                else:                                                    # round-robin: later speakers react to earlier ones
                    for p in participants:
                        t = await _speak(open_stream, p, messages_for(p, participants, convo), emit)
                        convo.append({"speaker": p["id"], "content": t})
            if conclude:
                mod = participants[0]; names = {x["id"]: x["name"] for x in participants}
                lines = "\n\n".join(f"{'User' if t['speaker'] == 'user' else names.get(t['speaker'], t['speaker'])}: {t['content']}" for t in convo
                                    if t.get("content") and t["content"] != DEBATE_NUDGE)
                summ = {**mod, "id": "summary", "name": "Summary"}
                await _speak(open_stream, {**summ}, [ChatMessage("system", CONCLUDE_PROMPT), ChatMessage("user", lines[-24000:])], emit)
        finally:
            await q.put(None)

    task = asyncio.create_task(drive())
    try:
        while (ev := await q.get()) is not None: yield ev
        yield {"done": True}
    finally:
        task.cancel()
