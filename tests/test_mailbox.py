import unittest
import base64
import hashlib
import json
import os
import tempfile
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
import app

class Mailbox(unittest.TestCase):
    def test_lifecycle(self):
        app.identity.set("dot")
        req = app.create_request("test", "instructions", "specialist", [{"type":"url","value":"https://example.com"}])
        rid = req["id"]
        self.assertEqual(req["refs"][0]["type"], "url")
        with self.assertRaises(ValueError):
            app.accept_request(rid)
        app.identity.set("specialist")
        app.accept_request(rid)
        with self.assertRaises(ValueError):
            app.accept_request(rid)
        app.submit_response(rid, "answer")
        with self.assertRaises(ValueError):
            app.acknowledge_response(rid)
        app.identity.set("dot")
        self.assertEqual(app.get_request(rid)["response"], "answer")
        self.assertIsNotNone(app.acknowledge_response(rid)["acknowledged"])
        app.identity.set("unrelated")
        with self.assertRaises(ValueError):
            app.get_request(rid)

    def test_workspace_isolation(self):
        try:
            for owner in ("alice", "bob"):
                for name in ("dot", "specialist"):
                    app.run("INSERT INTO participants(owner,name,token_hash) VALUES (?,?,?)",(owner,name,owner+name))
            app.workspace.set("alice")
            app.identity.set("dot")
            req=app.create_request("private","secret","specialist")
            app.workspace.set("bob")
            self.assertEqual(app.list_requests(),[])
            with self.assertRaises(ValueError):
                app.get_request(req["id"])
            app.identity.set("specialist")
            with self.assertRaises(ValueError):
                app.accept_request(req["id"])
            with self.assertRaises(ValueError):
                app.submit_response(req["id"],"wrong")
            app.identity.set("dot")
            with self.assertRaises(ValueError):
                app.acknowledge_response(req["id"])
        finally:
            app.workspace.set("legacy")

class NativeAttachment(unittest.TestCase):
    def test_native_file_protocol(self):
        # Exercise the actual HTTP MCP wire response with the pinned SDK.
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf0sAAAAASUVORK5CYII="
        )
        token = "test-native-file-token-1234567890"
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/json, text/event-stream"}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "DATABASE_PATH": os.path.join(temp, "native.db"),
            "HOSTED_FILE_DOMAINS": "oaiusercontent.com,openai.com",
        }), patch.dict(app.participants, {"native-test": token}), TestClient(app.app) as client:
            def rpc(method, params):
                response = client.post("/mcp", headers=headers, json={
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
                })
                self.assertEqual(response.status_code, 200, response.text)
                message = response.json()
                self.assertNotIn("error", message)
                return message["result"]

            tools = {t["name"]: t for t in rpc("tools/list", {})["tools"]}
            native = tools["upload_hosted_attachment"]
            self.assertEqual(native["_meta"]["openai/fileParams"], ["file"])
            schema = native["inputSchema"]
            self.assertIn("file", schema["required"])
            ref = schema["properties"]["file"]["$ref"]
            file_schema = schema["$defs"][ref.rsplit("/", 1)[-1]]
            self.assertEqual(file_schema["type"], "object")
            self.assertEqual(set(file_schema["required"]), {"download_url", "file_id"})
            self.assertEqual({k: v["type"] for k, v in file_schema["properties"].items()},
                             dict.fromkeys(("download_url", "file_id", "mime_type", "file_name"), "string"))
            self.assertIs(file_schema["additionalProperties"], False)
            for name in ("upload_attachment", "prepare_attachment_upload",
                         "get_attachment", "read_attachment_chunk", "create_request"):
                self.assertIn(name, tools)

            # Simulate a host-issued HTTPS reference, not a public network fetch.
            # The live transfer test is separate; this tests SDK parsing and storage.
            file = {"download_url": "https://files.oaiusercontent.com/test.png",
                    "file_id": "file-test", "mime_type": "image/png", "file_name": "test.png"}
            def download(request):
                self.assertEqual(str(request.url), file["download_url"])
                return httpx.Response(200, content=png, headers={"content-type": "image/png"})
            real_client = httpx.AsyncClient
            with patch.object(app.httpx, "AsyncClient",
                              side_effect=lambda **kw: real_client(transport=httpx.MockTransport(download), **kw)):
                result = rpc("tools/call", {"name": "upload_hosted_attachment", "arguments": {"file": file}})
                self.assertFalse(result.get("isError", False), result)
                meta = json.loads(result["content"][0]["text"])
                self.assertEqual(meta["sha256"], hashlib.sha256(png).hexdigest())
                self.assertEqual(meta["filename"], "test.png")
                self.assertEqual(meta["mime_type"], "image/png")
                self.assertEqual(meta["size"], len(png))
                result = rpc("tools/call", {"name": "read_attachment_chunk",
                                           "arguments": {"attachment_id": meta["id"]}})
                self.assertFalse(result.get("isError", False), result)
                self.assertEqual(base64.b64decode(json.loads(result["content"][0]["text"])["content_base64"]), png)
                result = rpc("tools/call", {"name": "upload_hosted_attachment",
                             "arguments": {"file": {**file, "download_url": "https://example.com/test.png"}}})
                self.assertTrue(result["isError"])
                result = rpc("tools/call", {"name": "upload_hosted_attachment",
                             "arguments": {"file": {**file, "unexpected": "value"}}})
                self.assertTrue(result["isError"])

if __name__ == "__main__":
    unittest.main()
