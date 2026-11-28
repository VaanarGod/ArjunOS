# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""The knowledge base: ordinary Markdown notes in a folder the user owns.

Shape rules ported from Sentient OS `Vault/VaultGenerator.swift` (`vaultPromptCore`), `Vault/CorpusSlicer.swift`, and the vault documentation:
  * the tree IS the index: self-describing folder and file names, because the main reader is another AI that sees a recursive `ls` first
  * a root README.md FIRST: a portrait of the person, then a map of the folder
  * root folders are life domains (few, at most ~10), every content note at depth >= 2, no stub folders
  * no frontmatter: each note opens with its `# Title`; `[[wikilinks]]` only to notes that exist; no em dashes in written text
  * TRUTH AND ATTRIBUTION: a confident false claim is worse than an omission; saved files and group chats are often about other people, so the portrait only states
    what the summaries state, and every summary already names whose fact it is
  * never mutate the live folder mid-run; never clobber what the user edited (Sentient: stage + atomic swap + a freshness check on the vault fingerprint)
  * the corpus is fed to the model in byte-budgeted slices, deterministically (`slice_notes`)
Changed for ArjunOS: Sentient has a frontier model write the files with file tools. A small local model cannot be trusted to do that, so the Python backend assembles the notes
DETERMINISTICALLY from the stored summaries (People, Groups, Documents, Notes, Timeline) and the model only writes the short README portrait, which has a deterministic fallback.
Instead of a staging directory swap, each file is written atomically (temp file + rename) after re-checking, right before the rename, that the user did not edit it meanwhile;
a manifest of content hashes tells ArjunOS's files from the user's, and a note the user changed is never overwritten.
"""
from __future__ import annotations
import hashlib, json, os, re, tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from .cyclestore import NoteDraft

MANIFEST = ".arjunos-knowledge.json"
MAX_BULLETS = 40                      # newest items kept per note; older ones are counted, not listed
_BAD = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]')


def safe_name(s: str, limit: int = 80) -> str:
    s = _BAD.sub(" ", s or "")
    s = " ".join(s.split()).strip(" .")
    return (s[:limit].strip(" .") or "Untitled")


def clean_text(s: str) -> str:
    """Written text: no em dashes (Sentient's style rule), and no stray [[wikilinks]] (they would dangle)."""
    s = (s or "").replace(" — ", ", ").replace("—", ", ").replace("[[", "[").replace("]]", "]")
    return " ".join(s.split())


def _day(ts: float) -> str: return datetime.fromtimestamp(ts).strftime("%b %d, %Y")
def _sha(t: str) -> str: return hashlib.sha256(t.encode("utf-8")).hexdigest()


CHAT_KINDS = ("imessage", "whatsapp")


def chat_label(kind: str) -> str:
    return {"imessage": "iMessage", "whatsapp": "WhatsApp"}.get(kind, kind)


def source_tag(n: NoteDraft) -> str:
    """How much to trust an item as a fact about the user (Sentient's `locSrc` source-trust tags)."""
    if n.kind in CHAT_KINDS and n.is_group: return f"{chat_label(n.kind)} group · {n.folder} · often about other people"
    if n.kind in CHAT_KINDS: return f"{chat_label(n.kind)} · {n.folder}"
    if n.kind == "note": return f"Apple Notes · {n.folder or 'Notes'} · user-authored note"
    low = n.source_id.lower()
    if low.endswith((".md", ".txt")): return f"{n.folder or 'file'} · user-authored note"
    return f"{n.folder or 'file'} · saved file, often about other people or topics"


# ---------------------------------------------------------------- corpus slicing (port of CorpusSlicer)
def render(n: NoteDraft, index: int) -> str:
    return f"#{index + 1} · [{source_tag(n)}] · {_day(n.item_date)}\n{clean_text(n.title)}: {clean_text(n.summary)}"


def slice_notes(notes: list, budget: int = 8_000, maximum_items: int = 40) -> list:
    """Split notes into byte-budgeted parts so no single prompt can exceed the model's context. Entries are never split;
    one entry larger than the budget gets its own slice. Deterministic."""
    slices, cur, used = [], [], 0
    for i, n in enumerate(notes):
        cost = len(render(n, i).encode("utf-8")) + 2
        if cur and (used + cost > budget or len(cur) >= max(1, maximum_items)):
            slices.append(cur); cur, used = [], 0
        cur.append(n); used += cost
    if cur: slices.append(cur)
    return slices


def portrait_prompt(notes: list, budget: int = 8_000) -> str | None:
    """One bounded prompt for the README portrait, from the newest slice. None when there is too little to say."""
    sl = slice_notes(notes, budget)
    if not sl or len(sl[0]) < 3: return None
    corpus = "\n\n".join(render(n, i) for i, n in enumerate(sl[0]))
    return ("Write the opening portrait of a person's private knowledge base, in the third person (\"the user\"), as 3 to 6 plain sentences.\n"
            "State ONLY what the notes below say about the user's own life. Each note has a source tag: group chats and saved files are often about OTHER people, "
            "so use them only when the note itself says the fact is the user's. A confident false claim is worse than an omission: if you are not sure, leave it out. "
            "Do not invent a job, a history or a relationship. No headings, no lists, no dashes.\n\nNOTES:\n" + corpus + "\n\nPortrait:")


def fallback_portrait(notes: list) -> str:
    kinds: dict = {}
    for n in notes:
        k = "conversations" if n.kind in CHAT_KINDS else "notes" if n.kind == "note" else "files"
        kinds[k] = kinds.get(k, 0) + 1
    parts = [f"{v} kept {k}" for k, v in sorted(kinds.items())]
    return ("This folder holds short, third-person summaries of what mattered in the user's messages and documents on this Mac"
            + (f" ({', '.join(parts)})." if parts else ".") + " It does not describe who the user is beyond what those summaries state.")


# ---------------------------------------------------------------- planning (pure: notes in, {path: markdown} out)
class _Names:
    """Wikilinks resolve by file name, so every note name must be unique across the whole folder."""
    def __init__(self): self.used: set = set()
    def take(self, base: str, disambig: str = "") -> str:
        for cand in (base, f"{base} ({disambig})" if disambig else None):
            if cand and cand.lower() not in self.used: self.used.add(cand.lower()); return cand
        i = 2
        while f"{base} {i}".lower() in self.used: i += 1
        self.used.add(f"{base} {i}".lower()); return f"{base} {i}"


def _bullets(items: list, fmt) -> str:
    items = sorted(items, key=lambda n: n.item_date, reverse=True)
    lines = [fmt(n) for n in items[:MAX_BULLETS]]
    if len(items) > MAX_BULLETS: lines.append(f"- {len(items) - MAX_BULLETS} older items are not listed here.")
    return "\n".join(lines)


def plan(notes: list, *, portrait: str | None = None, now: float | None = None) -> dict:
    """The whole knowledge base as {relative path: text}. Roots: People, Groups, Documents, Notes, Timeline (plus README.md)."""
    now = now or datetime.now().timestamp()
    names, out, link_of = _Names(), {}, {}
    names.used.add("readme")
    people: dict = {}; groups: dict = {}; docs: dict = {}; apple_notes: dict = {}
    for n in notes:
        if n.kind in CHAT_KINDS: (groups if n.is_group else people).setdefault(n.bucket, []).append(n)
        elif n.kind == "note": apple_notes.setdefault(f"notes:{n.folder or 'Notes'}", []).append(n)
        else: docs.setdefault(os.path.dirname(n.source_id) or n.folder, []).append(n)

    for bucket, items in sorted(people.items(), key=lambda kv: -max(n.item_date for n in kv[1])):
        name = names.take(safe_name(items[0].folder)); link_of[bucket] = name
        newest = max(n.item_date for n in items); oldest = min(n.item_date for n in items)
        out[f"People/{name}.md"] = (f"# {name}\n\nDirect messages with {clean_text(items[0].folder)} ({chat_label(items[0].kind)}). {len(items)} kept conversation slices, "
                                    f"from {_day(oldest)} to {_day(newest)}.\n\n## Notes, newest first\n"
                                    + _bullets(items, lambda n: f"- {_day(n.item_date)}, **{clean_text(n.title)}**: {clean_text(n.summary)}") + "\n")
    for bucket, items in sorted(groups.items(), key=lambda kv: -max(n.item_date for n in kv[1])):
        name = names.take(safe_name(items[0].folder), "group"); link_of[bucket] = name
        out[f"Groups/{name}.md"] = (f"# {name}\n\nGroup chat on {chat_label(items[0].kind)}. {len(items)} kept conversation slices. Most of what is said in a group is about other people, "
                                    f"so only things stated about the user are kept, and each note says whose fact it is.\n\n## Notes, newest first\n"
                                    + _bullets(items, lambda n: f"- {_day(n.item_date)}, **{clean_text(n.title)}**: {clean_text(n.summary)}") + "\n")
    for d, items in sorted(docs.items(), key=lambda kv: -max(n.item_date for n in kv[1])):
        base = safe_name(os.path.basename(d) or items[0].folder)
        name = names.take(base, safe_name(items[0].folder)); link_of[d] = name
        out[f"Documents/{name}.md"] = (f"# {name}\n\nDocuments from `{d}`. {len(items)} kept.\n\n## Notes, newest first\n"
                                       + _bullets(items, lambda n: f"- **{clean_text(n.title)}** ({safe_name(os.path.basename(n.source_id))}, {_day(n.item_date)}): {clean_text(n.summary)}") + "\n")

    for key, items in sorted(apple_notes.items(), key=lambda kv: -max(n.item_date for n in kv[1])):
        name = names.take(safe_name(items[0].folder or "Notes"), "Apple Notes"); link_of[key] = name
        out[f"Notes/{name}.md"] = (f"# {name}\n\nNotes from the Apple Notes folder {clean_text(items[0].folder or 'Notes')}. {len(items)} kept. "
                                   f"These are the user's own writing.\n\n## Notes, newest first\n"
                                   + _bullets(items, lambda n: f"- {_day(n.item_date)}, **{clean_text(n.title)}**: {clean_text(n.summary)}") + "\n")

    def target(n: NoteDraft) -> str:
        if n.kind in CHAT_KINDS: return link_of.get(n.bucket, "")
        if n.kind == "note": return link_of.get(f"notes:{n.folder or 'Notes'}", "")
        return link_of.get(os.path.dirname(n.source_id) or n.folder, "")
    months: dict = {}
    for n in notes: months.setdefault(datetime.fromtimestamp(n.item_date).strftime("%Y-%m"), []).append(n)
    for m, items in sorted(months.items(), reverse=True):
        name = names.take(m)
        lines = [f"- {datetime.fromtimestamp(n.item_date).strftime('%b %d')}: [[{target(n)}]]: **{clean_text(n.title)}**: {clean_text(n.summary)}" for n in sorted(items, key=lambda x: x.item_date, reverse=True)]
        out[f"Timeline/{name}.md"] = f"# {name}\n\nEverything kept from {name}, newest first.\n\n" + "\n".join(lines) + "\n"
        link_of[f"month:{m}"] = name

    def links(folder: str, rels: list, limit: int = 25) -> str:
        ns = [Path(r).stem for r in rels]
        shown = ", ".join(f"[[{x}]]" for x in ns[:limit])
        return f"- {folder}: {shown}" + (f", and {len(ns) - limit} more in {folder}/" if len(ns) > limit else "")
    mp = []
    for folder in ("People", "Groups", "Documents", "Notes", "Timeline"):
        rels = [r for r in out if r.startswith(folder + "/")]
        if rels: mp.append(links(folder, rels))
    k = {"imessage": sum(1 for n in notes if n.kind == "imessage"), "file": sum(1 for n in notes if n.kind == "file")}
    extra = "".join(f", {label} {c}" for label, c in (("WhatsApp", sum(1 for n in notes if n.kind == "whatsapp")), ("Apple Notes", sum(1 for n in notes if n.kind == "note"))) if c)
    out["README.md"] = ("# Knowledge base\n\n" + clean_text(portrait or fallback_portrait(notes)) + "\n\n## Map\n" + ("\n".join(mp) if mp else "Nothing has been kept yet.") +
                        f"\n\n## About this folder\nBuilt by ArjunOS on {_day(now)} from {len(notes)} kept items (iMessage {k['imessage']}, files {k['file']}{extra}). "
                        "These notes are written by software from short summaries made on this Mac by a local model, so they can be wrong or out of date. "
                        "Edit any note: ArjunOS will never overwrite a note you changed. Notes you add yourself are left alone, and hidden folders are ignored.\n")
    return out


# ---------------------------------------------------------------- publishing (atomic, edit-safe)
@dataclass
class BuildReport:
    written: list = field(default_factory=list)
    unchanged: int = 0
    removed: list = field(default_factory=list)
    kept_user_edits: list = field(default_factory=list)
    renamed: dict = field(default_factory=dict)         # wanted path -> path used (a file of the user's already had that name)

    def as_dict(self) -> dict:
        return {"written": len(self.written), "unchanged": self.unchanged, "removed": len(self.removed), "kept_user_edits": list(self.kept_user_edits),
                "renamed": dict(self.renamed)}


def _read(p: Path) -> str | None:
    try: return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError): return None


def _atomic_write(path: Path, text: str, expect_sha: str | None) -> bool:
    """Write via temp file + rename. Returns False when the file changed since we looked (the user saved it meanwhile): then nothing is replaced."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".arjunos-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        cur = _read(path)
        if (cur is None and expect_sha is not None) or (cur is not None and _sha(cur) != expect_sha):
            os.unlink(tmp); return False                                            # freshness check failed
        os.replace(tmp, path)
        return True
    except Exception:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def load_manifest(root: Path) -> dict:
    try: m = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError): m = {}
    return m if isinstance(m, dict) and isinstance(m.get("files"), dict) else {"version": 1, "files": {}}


def publish(root: str | Path, files: dict) -> BuildReport:
    """Write the planned notes into the knowledge folder without touching anything the user wrote or edited."""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest, rep = load_manifest(root), BuildReport()
    prior: dict = manifest["files"]
    new_files: dict = {}
    for rel, text in files.items():
        use = rel
        path = root / use
        cur = _read(path) if path.exists() else None
        if path.exists() and (rel not in prior):                                    # a file of the user's already has this name: use a different one
            stem, ext = os.path.splitext(rel)
            use = f"{stem} (ArjunOS){ext}"; path = root / use; cur = _read(path) if path.exists() else None
            rep.renamed[rel] = use
        known = prior.get(rel) or prior.get(use)
        if cur is not None and known is not None and _sha(cur) != known:
            rep.kept_user_edits.append(use); new_files[use] = known; continue       # the user edited it: never overwrite
        if cur is not None and _sha(cur) == _sha(text):
            rep.unchanged += 1; new_files[use] = _sha(text); continue
        if _atomic_write(path, text, _sha(cur) if cur is not None else None):
            rep.written.append(use); new_files[use] = _sha(text)
        else:
            rep.kept_user_edits.append(use); new_files[use] = known or ""           # edited while we worked
    for rel, old in prior.items():                                                  # notes ArjunOS wrote earlier that no longer apply
        if rel in new_files or rel in rep.renamed.values(): continue
        p = root / rel
        cur = _read(p) if p.exists() else None
        if cur is not None and _sha(cur) == old:
            try: p.unlink(); rep.removed.append(rel)
            except OSError: pass                                                    # unchanged since we wrote it: safe to remove; edited: it is the user's now
    for d in sorted({p.parent for p in (root / r for r in rep.removed)}, key=lambda x: -len(x.parts)):
        try: d.rmdir()
        except OSError: pass                                                        # not empty: leave it
    manifest = {"version": 1, "files": new_files}
    fd, tmp = tempfile.mkstemp(dir=root, prefix=".arjunos-m-")
    with os.fdopen(fd, "w", encoding="utf-8") as f: json.dump(manifest, f, indent=1)
    os.replace(tmp, root / MANIFEST)
    return rep


def remove_generated(root: str | Path) -> dict:
    """Reset: delete the notes ArjunOS wrote and the user has not edited. Edited notes and the user's own files stay."""
    root = Path(root)
    m, removed, kept = load_manifest(root), 0, 0
    for rel, old in m["files"].items():
        p = root / rel
        cur = _read(p) if p.exists() else None
        if cur is None: continue
        if _sha(cur) == old:
            try: p.unlink(); removed += 1
            except OSError: kept += 1
        else: kept += 1
    for d in sorted({(root / r).parent for r in m["files"]}, key=lambda x: -len(x.parts)):
        if d != root:
            try: d.rmdir()
            except OSError: pass
    try: (root / MANIFEST).unlink()
    except OSError: pass
    return {"removed": removed, "kept": kept}
