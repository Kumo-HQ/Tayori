# Cloudflare Workers compatibility probe (development only)

This is an isolated experiment, **not an installable Tayori server**. No account,
real credentials, live user data, or cloud resources are needed; use the local
Workers emulator exclusively. Do not deploy this unauthenticated probe.

Prerequisites: Python 3.13+, Node.js 22+, and [uv](https://docs.astral.sh/uv/).
From this directory:

```sh
uv run pywrangler dev --local --ip 127.0.0.1 --port 8787 --inspector-port 9230
```

In a second terminal:

```sh
python smoke.py
```

The probe checks package imports, FastAPI request handling, FastMCP tool
descriptor serialization (including the OpenAI file parameter metadata),
real stateless MCP initialize, repeated tools/list and a synthetic tools/call,
a synthetic raw binary larger than D1's row limit written to R2, and D1
transaction rollback using a duplicate primary key. It uses generated data
only and removes its test rows and objects. It validates the synthetic MCP transport only, not OAuth, workspace
permissions, or the complete Tayori application.

Candidate dependency versions differ from the Docker requirements; never
replace production pins without running the full Tayori regression suite.
See [the Cloudflare migration design](../../docs/cloudflare-deployment.md).
