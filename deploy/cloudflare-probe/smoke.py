"""Run only against a local pywrangler dev server."""
import hashlib
import json
import time
from urllib.request import Request, urlopen

base = "http://127.0.0.1:8787"
for attempt in range(90):
    try:
        with urlopen(base + "/health", timeout=4) as response:
            health = json.load(response)
        break
    except OSError:
        if attempt == 89:
            raise
        time.sleep(2)
assert health["status"] == "ok", health
assert health["pydantic"] == "2.14.4", health
assert health["tools"][0]["_meta"]["openai/fileParams"] == ["file"], health
def rpc(method, params, request_id):
    body = json.dumps({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}).encode()
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "MCP-Protocol-Version": "2025-06-18"}
    with urlopen(Request(base + "/mcp", data=body, headers=headers), timeout=30) as response:
        result = json.load(response)
    assert result["id"] == request_id and "error" not in result, result
    return result["result"]

init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                          "clientInfo": {"name": "probe", "version": "1"}}, 1)
assert init["serverInfo"]["name"] == "Tayori compatibility probe", init
for request_id in (2, 3):
    descriptor = rpc("tools/list", {}, request_id)["tools"][0]
    assert descriptor["name"] == "probe_file", descriptor
    assert descriptor["_meta"]["openai/fileParams"] == ["file"], descriptor
result = rpc("tools/call", {"name": "probe_file", "arguments": {"file": {"synthetic": True}}}, 4)
assert not result.get("isError"), result
payload = result.get("structuredContent")
if payload is None:
    payload = json.loads(result["content"][0]["text"])
assert payload["received"] is True, result
print("MCP initialize, repeated tools/list and tools/call passed")

with urlopen(Request(base + "/storage", method="POST"), timeout=60) as response:
    result = json.load(response)
expected = b"tayori-probe\x00\xff" * 250_000
assert result == {
    "size": len(expected),
    "sha256": hashlib.sha256(expected).hexdigest(),
    "d1_atomic_batch": True,
}, result
assert result["size"] > 2_000_000
print("Cloudflare probe passed", result)
