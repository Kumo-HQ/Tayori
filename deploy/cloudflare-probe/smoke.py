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
