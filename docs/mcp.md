# MCP servers

One JSON file per server in `~/Library/Application Support/JarvisOS/state/mcp/` (Tools → MCP Servers → **Reveal folder**).

```json
{ "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/you/Documents"], "env": {} }
```
```json
{ "url": "https://example.com/mcp", "headers": { "Authorization": "Bearer …" } }
```
Optional: `"enabled": false`, `"description": "…"`. The file name is the server name (lowercase letters, digits, `-`, `_`).

- **Add** in the app (paste one server or a whole `{"mcpServers": …}` block → one file each), or drop a file in the folder and press **Reload**.
- **Approve:** nothing runs until you review the summary and warnings and approve that file. Editing command/args/env/url/headers revokes approval.
- **Use:** connected tools are offered to the model. Every call asks for your approval unless you switch on *Always allow* for that one tool.
- Transports: stdio and Streamable HTTP. Not implemented: legacy HTTP+SSE, OAuth for remote servers.


## Model-independent tool calling (`services/python/src/jarvis_bridge/toolcall/`)

Any model can use any configured MCP server through one architecture. Nothing in it names a tool, a server or a model family.

| Piece | File | Job |
|---|---|---|
| Tool as reported | `spec.py` | Complete description and JSON schema, unchanged |
| Live catalog | `catalog.py` | What exists now; ranks, groups look-alike tools, fits a character budget, follows the server's own guidance |
| Argument checking | `schema.py` | Validates against the ORIGINAL schema; conservative repairs (text→number, value→list, null optionals), each reported; plain-language errors |
| Rendering | `render.py` | One-line signatures for text mode; compressed but valid schemas for native mode |
| Protocols | `protocol.py` | `NativeProtocol` (engine function calling) and `TextProtocol`; strict readers for `<tool name=…>`, `<tool_call>` and whole-reply JSON |
| One chat turn | `session.py` | Offer → read → check → run → report; retry, repeat and call limits; `find_tools` for more |
| Debug log | `trace.py` | Every step; only an `executed` entry can say a tool ran |
| Self-test | `selftest.py` | Run on YOUR machine with YOUR model |

**Rules enforced:** a request is never run until it is complete, names an offered tool and passes the tool's own schema. A refused request is not run and the model is told why. The model only ever receives what the server returned, or a statement that the call did not run. Results from tools are fenced as untrusted data. Tools are not offered at all while untrusted web text is in context.

**Protocol choice** (`mcp_tool_mode`): `auto` uses native function calling only when the engine says the model supports it (Ollama `/api/show`), otherwise the text protocol; `native` / `text` force one. An engine that rejects `tools` is switched to text for that model.

**On demand (2026-11-30):** servers start on their first tool call and stop after `idle_seconds` (default 300) without one; status shows "sleeping". Tool lists are cached in `<state>/mcp_tools_cache.json` so models still see the tools. Add `"keep_running": true` to a server's JSON to keep it always on.

**Built-in guides (`mcp/guides.py`):** for the Open-Meteo server ArjunOS adds instructions (geocode, then forecast, never web search), fills in the coordinates from this reply's geocoding when a small model leaves them out, asks for current and 3-day fields in the local time zone, and turns the forecast into plain dated lines. No separate weather service.

**Small models:** `mcp_tool_budget_chars` (default 3600) limits tool descriptions per turn. Real example: the Open-Meteo server publishes 17 tools and ~103,000 characters of schema; a model is shown about 3,000 characters.

**Connections:** servers auto-connect at start; a supervisor reconnects crashed or never-started servers with growing pauses (5 s to 5 min); a dead server is reconnected before a call is sent; a call cut off mid-flight is repeated only for tools that declare `readOnlyHint`; `tools/list_changed` refreshes the list; a server you disconnected yourself stays disconnected. A failed start now reports what the server printed. Servers started with `npx`/`uvx` get 60 s to initialize (first download). The bridge does not pass your environment to servers: behind a proxy or TLS-inspecting network, add that variable (for example `HTTPS_PROXY`, `NODE_EXTRA_CA_CERTS`, `NPM_CONFIG_USERCONFIG`) to the server's own `env`.

**Debugging:** MCP page → Tool calling card (mode, size, and the log). API: `GET /v1/mcp/tools` (complete schemas), `GET/DELETE /v1/mcp/trace`, `POST /v1/mcp/preview` (what a model would be shown, no model needed). File logging is off by default (`mcp_trace_to_file`).

**Verify with a real model:**
```
python -m jarvis_bridge.toolcall.selftest --model qwen3:4b
python -m jarvis_bridge.toolcall.selftest --model nemotron-mini:4b --mode text
```
It starts `npx -y open-meteo-mcp-server`, asks for the current weather in Cary, North Carolina, and prints PASS/FAIL for discovered, offered, requested, valid, executed and grounded.

**Verification status:** no real language model was run during development. Tool-calling behaviour was tested with model doubles that decide only from what they are shown, against the real `open-meteo-mcp-server` (started with `npx`) whose upstream HTTP calls went to a local stand-in. The Swift panel is syntax-checked only, not built.


## Credentials in the Keychain (added 2026-11-27)
Values of credential-looking `env` and `headers` entries are moved to the macOS login Keychain (service "ArjunOS MCP Secret") when a server is saved or imported,
and once for existing files when the bridge starts (a copy of each changed file is kept owner-only in `state/mcp-backup-<time>/`; delete it when you're satisfied).
The file keeps a reference such as `"GITHUB_TOKEN": "keychain:github/env/GITHUB_TOKEN"`; the value is read only to start the server. To change a secret, replace the
reference with the new value and save (this asks for approval again). Plain settings such as `DEBUG=1` stay in the file.
