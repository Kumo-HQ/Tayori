"""HTTP mailbox endpoint."""
from .service import list_requests

def inbox():
    return list_requests()
