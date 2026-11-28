"""Model-independent tool calling for MCP servers.

The pieces are kept apart on purpose, so a new model family or inference engine means adding one small class, not touching the rest:

  spec.py      what a tool IS (exactly as its server reported it)
  catalog.py   which tools exist right now, and which of them to show a model this turn
  schema.py    checking (and gently repairing) arguments against the tool's ORIGINAL JSON schema
  render.py    turning a schema into something a small model can read within a budget
  protocol.py  how one family of models is asked to call tools and how its answer is read (native function calling, or text)
  session.py   one chat turn: offer -> parse -> validate -> execute -> report back, with limits
  trace.py     a record of every step, separating "the model asked" from "the app did"
"""
