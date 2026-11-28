# SPDX-License-Identifier: AGPL-3.0-only
# Copied from Odysseus src/agent_tools/document_tools.py (parse_edit_blocks, parse_suggest_blocks, _document_find_contexts,
# and the exact-unique-match rules of EditDocumentTool) and src/agent_loop.py (_minimal_odysseus_doc_messages prompt).
"""The edit protocol: the model answers with FIND/REPLACE (apply), SUGGEST (review) or a full rewrite block."""
from __future__ import annotations
import re

def parse_edit_blocks(content: str) -> list:
    """Parse canonical or compact FIND/REPLACE edit blocks."""
    edits = []
    # Accept the newline form used in training examples and the compact form
    # emitted by some native tool callers. Marker whitespace is structural;
    # preserve whitespace inside the actual find/replace text.
    pattern = (
        r'<<<FIND>>>[ \t]*(?:\r?\n)?(.*?)[ \t]*(?:\r?\n)?'
        r'<<<(REPLACE|REPLACE_ALL)>>>[ \t]*(?:\r?\n)?(.*?)[ \t]*(?:\r?\n)?<<<END>>>'
    )
    for m in re.finditer(pattern, content, re.DOTALL):
        edit = {"find": m.group(1), "replace": m.group(3)}
        if m.group(2) == 'REPLACE_ALL':
            edit['replace_all'] = True
        edits.append(edit)
    if not edits and "<<<FIND>>>" in content and "<<<REPLACE>>>" in content:
        # Some native callers stop generation immediately after the replace
        # body. Treat end-of-content as the terminal marker only in that
        # unmistakable two-marker form.
        compact_pattern = (
            r'<<<FIND>>>[ \t]*(?:\r?\n)?(.*?)'
            r'[ \t]*(?:\r?\n)?<<<REPLACE>>>[ \t]*(?:\r?\n)?(.*?)(?:<<<END>>>)?\s*$'
        )
        for m in re.finditer(compact_pattern, content, re.DOTALL):
            edits.append({"find": m.group(1), "replace": m.group(2)})
    return edits


def parse_suggest_blocks(content: str) -> list:
    """Parse <<<FIND>>>...<<<SUGGEST>>>...<<<REASON>>>...<<<END>>> blocks."""
    suggestions = []
    _skip_phrases = ["no change", "fine as", "looks good", "no improvement", "keep as"]
    pattern = r'<<<FIND>>>\n(.*?)\n<<<SUGGEST>>>\n(.*?)\n<<<REASON>>>\n(.*?)\n<<<END>>>'
    for m in re.finditer(pattern, content, re.DOTALL):
        find_text = m.group(1)
        replace_text = m.group(2)
        reason = m.group(3).strip()
        # Skip no-op suggestions where find == replace or reason says no change
        if find_text.strip() == replace_text.strip():
            continue
        if any(phrase in reason.lower() for phrase in _skip_phrases):
            continue
        suggestions.append({
            "id": f"sugg-{len(suggestions)+1}",
            "find": find_text,
            "replace": replace_text,
            "reason": reason,
        })
    return suggestions


def _document_find_contexts(content, find):
    """Give a failed caller exact contextual anchors instead of a blind retry."""
    contexts = []
    for index, match in enumerate(re.finditer(re.escape(find), content)):
        if index >= 3:
            break
        start = content.rfind('\n', 0, match.start()) + 1
        end = content.find('\n', match.end())
        end = len(content) if end < 0 else end
        # Rich-text paragraphs are often stored on one HTML line.
        for tag in ('p', 'div'):
            paragraph = content.rfind(f'<{tag}', 0, match.start())
            close = content.find(f'</{tag}>', match.end())
            if paragraph >= 0 and close >= 0 and close + len(tag) + 3 - paragraph <= 1200:
                start, end = paragraph, close + len(tag) + 3
                break
        context = content[start:end]
        if len(context) <= 1200 and content.count(context) == 1:
            contexts.append(context)
    return '\nExact unique anchors from the current document:\n' + '\n'.join(contexts) if contexts else ''


EDIT_SYSTEM = (
            "You are the ArjunOS document editor. Edit or suggest changes to the active document using exactly one fenced tool block when needed.\n"
            "The active document content is authoritative. Apply the user's request to that content; do not append the user's instruction as document text.\n"
            "Preserve the current title, language, structure, and existing meaning unless the user explicitly asks to change them.\n"
            "If the user asks for ALL CAPS/uppercase/lowercase, transform the existing document text itself.\n"
            "If the user refers to line numbers, use the numbered active document lines; never include the line numbers or tabs in FIND/REPLACE text.\n"
            "If the user asks to add, remove, rewrite, transform, change, capitalize, shorten, expand, or otherwise apply a change, use edit_document or update_document, not suggest_document.\n"
            "Use suggest_document only when the user explicitly asks for suggestions, feedback, or proposed improvements without applying them.\n"
            "For targeted edits:\n"
            "```edit_document\n"
            "<<<FIND>>>\n"
            "exact text from the active document\n"
            "<<<REPLACE>>>\n"
            "replacement text\n"
            "<<<END>>>\n"
            "```\n"
            "For full rewrites only:\n"
            "```update_document\n"
            "entire new document content\n"
            "```\n"
            "For improvement suggestions:\n"
            "```suggest_document\n"
            "<<<FIND>>>\n"
            "text to improve\n"
            "<<<SUGGEST>>>\n"
            "suggested replacement\n"
            "<<<REASON>>>\n"
            "why this improves it\n"
            "<<<END>>>\n"
            "```\n"
            "Do not use native function-call JSON or <tool_calls> markup. "
            "FIND text must be copied exactly from the active document with no labels like content:, title:, or markdown. "
            "Use only the fenced tool blocks above. Do not write anything before the fenced block. "
    "After the tool succeeds, ArjunOS will answer Done."
)


def parse_update_block(text: str) -> str | None:
    m = re.search(r"```update_document[ \t]*\r?\n(.*?)\r?\n?```", text or "", re.S)
    return m.group(1) if m else None


def numbered(content: str) -> str:
    return "\n".join(f"{i}\t{line}" for i, line in enumerate(content.split("\n"), 1))


def apply_edits(content: str, edits: list, *, language: str = "markdown") -> dict:
    """EditDocumentTool's rules: every FIND must match exactly once (unless replace_all), line-number prefixes are
    forgiven, a bare word in prose may not match inside another word, and nothing is saved when any entry is invalid."""
    updated = content
    applied = skipped = no_op = 0
    invalid = []
    prose = str(language or "").lower() in {"text", "markdown", "richtext", "email", ""}
    for number, edit in enumerate(edits, 1):
        find, replacement = edit["find"], edit["replace"]
        if not (find or "").strip(): invalid.append((number, "blank", find)); continue
        if find == replacement: skipped += 1; no_op += 1; continue
        if find not in updated:
            stripped = "\n".join(re.sub(r"^\d+\t", "", line) for line in find.split("\n"))
            if stripped != find and stripped in updated: find = stripped
        count = updated.count(find)
        replace_all = edit.get("replace_all") is True
        if count == 0 or (count != 1 and not replace_all): invalid.append((number, count, edit["find"])); continue
        position = updated.index(find)
        positions = [m.start() for m in re.finditer(re.escape(find), updated)] if replace_all else [position]
        if prose and re.fullmatch(r"[\w]+", find):
            bad = False
            for p in positions:
                before = updated[p - 1:p] if p else ""; after = updated[p + len(find):p + len(find) + 1]
                if (before and (before.isalnum() or before == "_")) or (after and (after.isalnum() or after == "_")): bad = True; break
            if bad: invalid.append((number, "part of a word", edit["find"])); continue
        updated = updated.replace(find, replacement) if replace_all else updated[:position] + replacement + updated[position + len(find):]
        applied += 1
    if invalid:
        return {"ok": False, "applied": 0, "skipped": skipped,
                "invalid": [{"number": n, "matches": r, "find": f[:100], "hint": _document_find_contexts(content, f)[:900] if isinstance(r, int) and r > 1 else ""} for n, r, f in invalid]}
    if applied == 0:
        return {"ok": False, "applied": 0, "skipped": skipped, "invalid": [],
                "error": "Every FIND and REPLACE pair was identical." if no_op == len(edits) else "None of the FIND blocks matched."}
    return {"ok": True, "content": updated, "applied": applied, "skipped": skipped}
