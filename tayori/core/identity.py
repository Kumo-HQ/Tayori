"""Shared participant identity and workspace context for HTTP and MCP requests."""
import json
import os
from contextvars import ContextVar

participants = json.loads(os.getenv("PARTICIPANTS_JSON", "{}"))
if len(set(participants.values())) != len(participants) or any(len(t)<24 or t.startswith("replace-") for t in participants.values()):
    raise RuntimeError("Configure distinct random participant tokens (at least 24 characters)")
identity = ContextVar("identity")
workspace = ContextVar("workspace", default="legacy")
