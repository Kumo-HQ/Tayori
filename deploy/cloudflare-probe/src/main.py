"""Local-only compatibility experiment; not a production Tayori endpoint."""
from fastapi import FastAPI
from workers import asgi, WorkerEntrypoint
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
import authlib
import httpx
import httpcore
import itsdangerous
import jsonschema
import pydantic
from mcp.server.fastmcp import FastMCP

app = FastAPI()
def make_mcp():
    mcp = FastMCP("Tayori compatibility probe", stateless_http=True, json_response=True)

    @mcp.tool()
    async def probe_file(file: dict) -> dict:
        """Synthetic file parameter; does not transfer or store user files."""
        return {"received": bool(file)}

    @mcp._mcp_server.list_tools()
    async def list_tools_with_metadata():
        tools = await mcp.list_tools()
        for tool in tools:
            if tool.name == "probe_file":
                tool.meta = {"openai/fileParams": ["file"]}
        return tools

    return mcp


def make_mcp_app():
    # Workers starts and stops the ASGI lifespan for each HTTP request.
    # FastMCP's session manager is single-use, so create a fresh stateless
    # dispatcher per request, rather than restarting a used manager.
    mcp = make_mcp()

    @asynccontextmanager
    async def lifespan(_):
        async with mcp.session_manager.run():
            yield

    http = FastAPI(lifespan=lifespan)
    http.mount("/", mcp.streamable_http_app())
    return http


@app.get("/health")
async def health():
    tools = await make_mcp().list_tools()
    for tool in tools:
        if tool.name == "probe_file":
            tool.meta = {"openai/fileParams": ["file"]}
    return {
        "status": "ok",
        "pydantic": pydantic.__version__,
        "tools": [tool.model_dump(by_alias=True, exclude_none=True) for tool in tools],
    }




# This uses only synthetic data and local emulator bindings.
from fastapi import Request
from pyodide.ffi import to_js
import hashlib
import uuid


@app.post("/storage")
async def storage(request: Request):
    env = request.scope["env"]
    key = str(uuid.uuid4())
    second = key + "-second"
    data = b"tayori-probe\x00\xff" * 250_000
    digest = hashlib.sha256(data).hexdigest()
    db = env.PROBE_DB
    bucket = env.PROBE_BUCKET
    await db.prepare("CREATE TABLE IF NOT EXISTS probe (id TEXT PRIMARY KEY, digest TEXT NOT NULL)").run()
    try:
        await bucket.put(key, to_js(data))
        obj = await bucket.get(key)
        if obj is None:
            raise RuntimeError("R2 object missing")
        received = bytes(await obj.arrayBuffer())
        if received != data:
            raise RuntimeError("Binary round trip failed")
        # The Workers binding wrapper converts Python lists and unwraps
        # prepared statement proxies. Do not call to_js on those wrappers.
        # First check a successful batch, so an unsupported batch conversion
        # cannot accidentally count as an expected rollback in the next test.
        await db.batch([
            db.prepare("INSERT INTO probe VALUES (?, ?)").bind(key, digest),
            db.prepare("INSERT INTO probe VALUES (?, ?)").bind(second, digest),
        ])
        total = await db.prepare("SELECT count(*) AS n FROM probe WHERE id IN (?, ?)").bind(key, second).first("n")
        if total != 2:
            raise RuntimeError("D1 batch did not write both records")
        await db.prepare("DELETE FROM probe WHERE id IN (?, ?)").bind(key, second).run()
        # Verify atomic rollback rather than assuming D1 acts like sqlite3.
        rolled_back = False
        try:
            await db.batch([
                db.prepare("INSERT INTO probe VALUES (?, ?)").bind(key, digest),
                db.prepare("INSERT INTO probe VALUES (?, ?)").bind(key, digest),
            ])
        except Exception:
            rolled_back = True
        found = await db.prepare("SELECT count(*) AS n FROM probe WHERE id=?").bind(key).first("n")
        if not rolled_back or found != 0:
            raise RuntimeError("D1 batch was not rolled back")
        await db.prepare("INSERT INTO probe VALUES (?, ?)").bind(key, digest).run()
        stored = await db.prepare("SELECT digest FROM probe WHERE id=?").bind(key).first("digest")
        if stored != digest:
            raise RuntimeError("D1 metadata round trip failed")
        return {"size": len(data), "sha256": digest, "d1_atomic_batch": True}
    finally:
        await db.prepare("DELETE FROM probe WHERE id IN (?, ?)").bind(key, second).run()
        await bucket.delete(key)
class Default(WorkerEntrypoint):
    async def fetch(self, request):
        selected = make_mcp_app() if urlsplit(request.url).path == "/mcp" else app
        return await asgi.fetch(selected, request, self.env, self.ctx)
