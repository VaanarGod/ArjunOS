"""A tool exactly as its MCP server reported it. Nothing here is rewritten for a model: shortening happens in render.py, and validation always uses
the complete original schema."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolSpec:
    server: str
    name: str                                  # the tool's name on its server, unchanged
    description: str = ""                      # complete
    input_schema: dict = field(default_factory=lambda: {"type": "object", "properties": {}})      # complete
    annotations: dict = field(default_factory=dict)
    title: str = ""

    @property
    def qualified(self) -> str: return f"{self.server}.{self.name}"

    @property
    def read_only(self) -> bool: return self.annotations.get("readOnlyHint") is True

    @property
    def schema_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.input_schema, sort_keys=True, default=str).encode()).hexdigest()[:12]

    @staticmethod
    def from_mcp(server: str, raw: object) -> "ToolSpec | None":
        """None when the entry is not a usable tool (no name). A missing or malformed schema becomes 'no arguments', never an exception."""
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip(): return None
        sch = raw.get("inputSchema")
        ann = raw.get("annotations")
        return ToolSpec(server=server, name=raw["name"], description=str(raw.get("description") or ""),
                        input_schema=sch if isinstance(sch, dict) else {"type": "object", "properties": {}},
                        annotations=ann if isinstance(ann, dict) else {}, title=str(raw.get("title") or ""))
