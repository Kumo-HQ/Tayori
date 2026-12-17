"""HTTP authentication; narrowly scoped download URLs retain their existing exemption."""
import os
import re
import secrets
from fastapi import Request
from fastapi.responses import JSONResponse
from ..core.database import run
from ..core.identity import identity, workspace, participants
from .security import digest

async def auth(request: Request, call_next):
    # Only these narrowly scoped methods authenticate with scoped URL tokens.
    if request.method == "POST" and re.fullmatch(r"/api/attachment-upload/[A-Za-z0-9_-]{43}", request.url.path):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
    if request.method in ("GET", "HEAD") and re.fullmatch(r"/api/attachment-download/[0-9a-f-]{36}", request.url.path):
        return await call_next(request)
    if request.url.path.startswith(("/dashboard/","/oauth/","/.well-known/","/ui-assets/")) or request.url.path in {"/health", "/", "/login", "/logout", "/dashboard", "/auth/oidc", "/auth/callback"}:
        return await call_next(request)
    header=request.headers.get("authorization","")
    token=header[7:] if header.startswith("Bearer ") else ""
    who=next((name for name, key in participants.items() if secrets.compare_digest(token,key)),None)
    owner="legacy"
    if who is None and token:
        row=run("SELECT owner,name FROM participants WHERE token_hash=?",(digest(token),),True)
        if row: owner,who=row["owner"],row["name"]
    if who is None and token:
        row=run("SELECT owner,participant FROM oauth_tokens WHERE hash=? AND expires>?",(digest(token),int(__import__("time").time())),True)
        if row: owner,who=row["owner"],row["participant"]
    if who is None: return JSONResponse({"error":"Unauthorized"},status_code=401,headers={"WWW-Authenticate":'Bearer resource_metadata="'+os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")+'/.well-known/oauth-protected-resource/mcp"'})
    scope=workspace.set(owner)
    ctx=identity.set(who)
    try: return await call_next(request)
    finally:
        identity.reset(ctx)
        workspace.reset(scope)
