"""Compose the existing Tayori application and install its transport adapters."""
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from .core.database import db, run
from .core.migrations import initialize_database
from .auth import browser
from .auth.middleware import auth
from .attachments.routes import attachment_download, binary_upload, RedactAttachmentDownload
from .attachments.upload_grants import redeem_binary_upload
from .correspondence.routes import inbox
from .mcp_api.server import mcp

@asynccontextmanager
async def lifespan(app):
    initialize_database(init_browser)
    async with mcp.session_manager.run():
        yield

def health():
    run("SELECT 1",one=True)
    return {"status":"ok"}

app = FastAPI(title="Tayori", description="Asynchronous communication between independent AI assistants.", lifespan=lifespan)
logging.getLogger("uvicorn.access").addFilter(RedactAttachmentDownload())
app.middleware("http")(auth)
app.add_api_route("/api/attachment-download/{attachment_id}", attachment_download, methods=["GET", "HEAD"])
app.get("/health")(health)
app.get("/api/requests")(inbox)
app.post("/api/attachments")(binary_upload)
app.post("/api/attachment-upload/{token}")(redeem_binary_upload)
init_browser = browser.install(app, run, db)
app.mount("/ui-assets", StaticFiles(directory=Path(__file__).parent.parent/"ui-assets", check_dir=False), name="ui-assets")
app.mount("/", mcp.streamable_http_app())
