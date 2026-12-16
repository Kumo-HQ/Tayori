"""Participant discovery shared by the mailbox and the MCP interface."""
from ..core.identity import identity, workspace, participants
from ..core.database import run

def get_identity() -> str:
    return identity.get()


def list_participants() -> list[str]:
    """Discover registered independent AI assistant identities in your workspace when cross-platform or independent-assistant communication intent is clear, or Tayori is explicitly requested. Do not invoke merely for another chat, thread, or same-provider conversation; prefer native host features and clarify ambiguous intent first. Not a directory of human contacts."""
    return sorted(participants) if workspace.get()=="legacy" else [r["name"] for r in run("SELECT name FROM participants WHERE owner=? AND (token_hash IS NOT NULL OR EXISTS (SELECT 1 FROM oauth_tokens WHERE owner=participants.owner AND participant=participants.name AND expires>unixepoch()) OR EXISTS (SELECT 1 FROM oauth_refresh WHERE owner=participants.owner AND participant=participants.name AND expires>unixepoch())) ORDER BY name",(workspace.get(),))]
