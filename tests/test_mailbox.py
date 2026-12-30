import unittest
import base64
import hashlib
import json
import os
import tempfile
import sqlite3
import socket
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
import httpx
from fastapi.testclient import TestClient
from app import app
from tayori.core.identity import identity, workspace, participants
from tayori.core.database import run
from tayori.correspondence import service as mailbox
from tayori.attachments import tools as attachment_tools

class Mailbox(unittest.TestCase):
    def test_lifecycle(self):
        identity.set("dot")
        req = mailbox.create_request("test", "instructions", "specialist", [{"type":"url","value":"https://example.com"}])
        rid = req["id"]
        self.assertEqual(req["refs"][0]["type"], "url")
        self.assertIs(req["expects_response"], True)
        with self.assertRaises(ValueError):
            mailbox.accept_request(rid)
        identity.set("specialist")
        mailbox.accept_request(rid)
        with self.assertRaises(ValueError):
            mailbox.accept_request(rid)
        mailbox.submit_response(rid, "answer")
        with self.assertRaises(ValueError):
            mailbox.acknowledge_response(rid)
        identity.set("dot")
        self.assertEqual(mailbox.get_request(rid)["response"], "answer")
        self.assertIsNotNone(mailbox.acknowledge_response(rid)["acknowledged"])
        identity.set("unrelated")
        with self.assertRaises(ValueError):
            mailbox.get_request(rid)

    def test_one_way_message(self):
        identity.set("dot")
        req=mailbox.create_request("Daily summary", "FYI only", "specialist", expects_response=False)
        rid=req["id"]
        self.assertIs(req["expects_response"], False)
        self.assertEqual(req["status"], "pending")
        with self.assertRaises(ValueError):
            mailbox.accept_request(rid)
        identity.set("specialist")
        self.assertIs(mailbox.get_request(rid)["expects_response"], False)
        delivered=mailbox.accept_request(rid)
        self.assertEqual(delivered["status"], "completed")
        self.assertIsNone(delivered["response"])
        self.assertIsNone(delivered["lease_until"])
        self.assertIsNotNone(delivered["completed"])
        with self.assertRaises(ValueError):
            mailbox.submit_response(rid,"unwanted reply")
        with self.assertRaises(ValueError):
            mailbox.accept_request(rid)
        identity.set("dot")
        self.assertEqual(mailbox.get_request(rid)["status"], "completed")
        with self.assertRaises(ValueError):
            mailbox.acknowledge_response(rid)

    def test_workspace_isolation(self):
        try:
            for owner in ("alice", "bob"):
                for name in ("dot", "specialist"):
                    run("INSERT INTO participants(owner,name,token_hash) VALUES (?,?,?)",(owner,name,owner+name))
            workspace.set("alice")
            identity.set("dot")
            req=mailbox.create_request("private","secret","specialist")
            workspace.set("bob")
            self.assertEqual(mailbox.list_requests(),[])
            with self.assertRaises(ValueError):
                mailbox.get_request(req["id"])
            identity.set("specialist")
            with self.assertRaises(ValueError):
                mailbox.accept_request(req["id"])
            with self.assertRaises(ValueError):
                mailbox.submit_response(req["id"],"wrong")
            identity.set("dot")
            with self.assertRaises(ValueError):
                mailbox.acknowledge_response(req["id"])
        finally:
            workspace.set("legacy")

class LegacyMigration(unittest.TestCase):
    def test_existing_database_survives_startup(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "DATABASE_PATH": os.path.join(temp, "legacy.db")
        }):
            with sqlite3.connect(os.environ["DATABASE_PATH"]) as conn:
                conn.execute("""CREATE TABLE requests(
                    id text PRIMARY KEY, creator text NOT NULL, assignee text NOT NULL,
                    title text NOT NULL, instructions text NOT NULL, refs text NOT NULL,
                    status text NOT NULL DEFAULT 'pending', created text NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    lease_until text, response text, response_refs text, completed text, acknowledged text)""")
                conn.execute("INSERT INTO requests(id,creator,assignee,title,instructions,refs) VALUES (?,?,?,?,?,?)",
                             ("historical", "dot", "specialist", "legacy title", "legacy content", "[]"))
            # Run the production initializer twice against a pre-workspace database.
            from tayori.application import init_browser
            from tayori.core.migrations import initialize_database
            initialize_database(init_browser)
            initialize_database(init_browser)
            row=run("SELECT * FROM requests WHERE id=?", ("historical",), True)
            self.assertEqual(row["workspace"], "legacy")
            self.assertIs(row["expects_response"], True)
            self.assertEqual(row["instructions"], "legacy content")
            self.assertEqual(row["status"], "pending")
            self.assertIsNone(row["dispatch_id"])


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
            "HOSTED_FILE_POLICY":"strict",
            "HOSTED_FILE_DOMAINS": "oaiusercontent.com,openai.com",
            "PUBLIC_URL": "https://tayori.example",
        }), patch.dict(participants, {"native-test": token, "native-reader": token+"-reader", "native-stranger": token+"-stranger"}), TestClient(app) as client:
            def rpc(method, params, caller=token):
                response = client.post("/mcp", headers={**headers, "Authorization": f"Bearer {caller}"}, json={
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
                })
                self.assertEqual(response.status_code, 200, response.text)
                message = response.json()
                self.assertNotIn("error", message)
                return message["result"]

            tools = {t["name"]: t for t in rpc("tools/list", {})["tools"]}
            self.assertEqual(list(tools), [
                "get_identity", "list_participants", "upload_attachment",
                "upload_hosted_attachment", "get_attachment_download_url", "get_attachment",
                "read_attachment_chunk", "list_attachments", "delete_unattached_file",
                "create_request", "create_multi_request", "get_dispatch", "list_requests",
                "get_request", "accept_request", "submit_response", "acknowledge_response",
                "prepare_attachment_upload",
                "create_hub", "create_channel", "create_artifact", "list_resources",
                "list_permissions", "grant_access", "revoke_access", "transfer_ownership",
                "list_activity", "get_channel", "get_channel_schema", "set_channel_schema", "publish_channel", "publish_channel_records",
                "list_channel_records", "get_artifact", "update_artifact",
                "bind_artifact_channel", "list_artifact_bindings", "approve_artifact_binding", "revoke_artifact_binding", "get_artifact_data",
                "get_attachment_download_urls", "link_artifact_image", "list_artifact_images", "unlink_artifact_image", "prepare_binary_upload", "import_external_file", "delete_resource",
                "bind_artifact_action", "list_artifact_actions", "approve_artifact_action", "revoke_artifact_action",
                "set_artifact_script", "list_artifact_scripts", "revoke_artifact_script",
                "propose_artifact_script", "list_artifact_script_proposals",
                "approve_artifact_script_proposal", "reject_artifact_script_proposal",
                "get_muse_widget_guidance",
            ])

            self.assertIn("responsive",tools["create_artifact"]["description"])
            for guidance in ("responsive dashboard", "fullscreen", "mobile-first", "horizontal overflow"):
                self.assertIn(guidance,tools["update_artifact"]["description"])
            self.assertNotIn("schema",tools["create_channel"]["inputSchema"]["required"])
            self.assertIn("expected_schema_version",tools["set_channel_schema"]["inputSchema"]["required"])
            contract={"type":"object","properties":{"cpu":{"type":"number"}},"required":["cpu"]}
            def call(name,arguments):
                result=rpc("tools/call",{"name":name,"arguments":arguments})
                self.assertFalse(result.get("isError",False),result)
                return json.loads(result["content"][0]["text"])
            # Opt-in provider guidance uses the actual authenticated MCP entry point.
            widget_tool = tools["get_muse_widget_guidance"]
            self.assertIn("Muse iOS Home Screen widgets", widget_tool["description"])
            self.assertEqual(widget_tool["inputSchema"]["properties"], {})
            guide = call("get_muse_widget_guidance", {})
            self.assertEqual(guide["guide_version"], 2)
            provider = guide["publisher_and_provider"]
            self.assertEqual(provider["documented_ios_widget_consumer"], "Muse")
            publisher_rules = " ".join(provider["rules"])
            for phrase in ("ChatGPT, Gemini, Grok", "budgeted snapshots, not real-time",
                           "list_participants", "user authorization",
                           "create_request", "does not wake Muse",
                           "do not claim success"):
                self.assertIn(phrase, publisher_rules)
            coordination = guide["refresh_coordination"]
            self.assertEqual(coordination["schedule_modes"], ["one_off", "recurring", "irregular"])
            self.assertEqual(coordination["example_publish_time"], "13:00")
            self.assertEqual(coordination["example_consumer_check_time"], "13:15")
            self.assertEqual(coordination["example_timezone"], "America/Toronto")
            self.assertEqual(coordination["example_offset_minutes"], 15)
            schedule_rules = " ".join(coordination["rules"])
            for phrase in ("multiple times per day", "weekly", "no daily-only requirement",
                           "bounded retry with backoff", "does not wake clients",
                           "replace obsolete consumer checks"):
                self.assertIn(phrase, schedule_rules)
            self.assertEqual(guide["data_sync"]["suggested_check_interval_minutes"], 30)
            self.assertEqual(guide["snapshot_render"]["suggested_ios_refresh_interval_minutes"], 60)
            sync_rules = " ".join(guide["data_sync"]["rules"])
            self.assertIn("An unchanged check must not write/touch the renderable snapshot", sync_rules)
            self.assertIn("invalidate/refetch the affected stored-snapshot query once", sync_rules)
            render_rules = " ".join(guide["snapshot_render"]["rules"])
            self.assertIn("24 requested periodic refreshes per day", render_rules)
            self.assertIn("deduplicate against the change-triggered reload", render_rules)
            self.assertIn("no fixed display deadline", render_rules)
            self.assertIn("afternoon publication", " ".join(guide["diagnose_and_verify"]))
            self.assertIn("foreground-only read", " ".join(guide["client_query_cache"]["rules"]))
            self.assertEqual(guide["client_query_cache"]["example_tanstack_query_options"], {
                "staleTime": 0, "refetchOnMount": "always",
                "refetchOnWindowFocus": "always", "refetchOnReconnect": "always",
                "refetchInterval": 60000,
            })
            self.assertIn("iOS controls actual execution", " ".join(guide["snapshot_render"]["rules"]))
            self.assertIn("visibility return", " ".join(guide["client_query_cache"]["rules"]))
            self.assertIn("get_artifact_data", " ".join(guide["source_contract"]))
            self.assertIn("list_artifact_images", " ".join(guide["source_contract"]))
            self.assertIn("discard the signed URL", " ".join(guide["private_image"]))
            self.assertIn("remove the affected cached", " ".join(guide["private_image"]))
            self.assertIn("WITHOUT opening", " ".join(guide["diagnose_and_verify"]))
            self.assertEqual(set(tools["delete_resource"]["inputSchema"]["required"]),{"resource_id","confirm"})
            disposable=call("create_artifact",{"title":"Disposable wire dashboard"})["id"]
            call("grant_access",{"resource_id":disposable,"participant":"native-reader","role":"assigner"})
            denied=rpc("tools/call",{"name":"delete_resource","arguments":{"resource_id":disposable,"confirm":True}},token+"-reader")
            self.assertTrue(denied.get("isError"))
            unconfirmed=rpc("tools/call",{"name":"delete_resource","arguments":{"resource_id":disposable,"confirm":False}})
            self.assertTrue(unconfirmed.get("isError"))
            self.assertTrue(call("delete_resource",{"resource_id":disposable,"confirm":True})["deleted"])
            channel=call("create_channel",{"title":"Wire schema","schema":contract})
            self.assertEqual(channel["schema_version"],1)
            self.assertEqual(call("get_channel_schema",{"channel_id":channel["id"]})["bindable_fields"],{"cpu":["number"]})
            invalid=rpc("tools/call",{"name":"publish_channel","arguments":{"channel_id":channel["id"],"value":{"cpu":"wrong"},"expected_version":0}})
            self.assertTrue(invalid.get("isError"))
            self.assertEqual(call("publish_channel",{"channel_id":channel["id"],"value":{"cpu":42},"expected_version":0})["version"],1)
            self.assertEqual(call("set_channel_schema",{"channel_id":channel["id"],"schema":None,"expected_schema_version":1})["schema_version"],2)

            for tool_name in ("create_request", "create_multi_request"):
                expected=tools[tool_name]["inputSchema"]["properties"]["expects_response"]
                self.assertEqual(expected["type"], "boolean")
                self.assertIs(expected["default"], True)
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
                         "get_attachment", "get_attachment_download_url", "read_attachment_chunk", "create_request"):
                self.assertIn(name, tools)

            # Simulate a host-issued HTTPS reference, not a public network fetch.
            # The live transfer test is separate; this tests SDK parsing and storage.
            file = {"download_url": "https://files.oaiusercontent.com/test.png",
                    "file_id": "file-test", "mime_type": "image/png", "file_name": "test.png"}
            def download(request):
                self.assertEqual(str(request.url), file["download_url"])
                return httpx.Response(200, content=png, headers={"content-type": "image/png"})
            real_client = httpx.AsyncClient
            with patch.object(attachment_tools.httpx, "AsyncClient",
                              side_effect=lambda **kw: real_client(**(kw|{"transport":httpx.MockTransport(download)}))):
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
                fallback=json.loads(result["content"][0]["text"])
                self.assertNotIn("content_base64",fallback)
                self.assertEqual(fallback["transfer"],"binary_url")
                url=urlsplit(fallback["download_url"])
                self.assertEqual(client.get(url.path+"?"+url.query).content,png)
                normal=rpc("tools/call",{"name":"get_attachment","arguments":{"attachment_id":meta["id"]}})
                self.assertTrue(all(x["type"]=="text" for x in normal["content"]))
                self.assertNotIn("content_base64",normal["content"][0]["text"])
                bulk=rpc("tools/call",{"name":"get_attachment_download_urls","arguments":{"attachment_ids":[meta["id"]]}})
                self.assertFalse(bulk.get("isError",False))
                self.assertIn("download_url",bulk["content"][0]["text"])
                result = rpc("tools/call", {"name": "upload_hosted_attachment",
                             "arguments": {"file": {**file, "download_url": "https://example.com/private-path.png?sig=private-token"}}})
                self.assertTrue(result["isError"])
                diagnostic=result["content"][0]["text"]
                self.assertIn("HOSTED_FILE_DOMAIN_REJECTED",diagnostic)
                self.assertIn("rejected hostname 'example.com'",diagnostic)
                self.assertIn("Effective HOSTED_FILE_DOMAINS: oaiusercontent.com, openai.com",diagnostic)
                self.assertNotIn("private-path",diagnostic)
                self.assertNotIn("private-token",diagnostic)
                result = rpc("tools/call", {"name": "upload_hosted_attachment",
                             "arguments": {"file": {**file, "unexpected": "value"}}})
                self.assertTrue(result["isError"])

            # Verify diagnostic codes and redaction on the actual pinned MCP wire.
            def dns_failure(request):
                try:
                    raise socket.gaierror(socket.EAI_NONAME,"private-token")
                except socket.gaierror as exc:
                    raise httpx.ConnectError("private-path",request=request) from exc
            for handler,code in (
                (dns_failure,"HOSTED_FILE_DNS_FAILED"),
                (lambda request:httpx.Response(403,content=b"private-token"),"HOSTED_FILE_REFERENCE_UNAVAILABLE"),
                (lambda request:httpx.Response(302,headers={"location":"https://redirect.example/private-path?sig=private-token"}),"HOSTED_FILE_REDIRECT_BLOCKED"),
                (lambda request:httpx.Response(500,content=b"private-token"),"HOSTED_FILE_HTTP_FAILED"),
            ):
                with patch.object(attachment_tools.httpx,"AsyncClient",side_effect=lambda **kw:real_client(**(kw|{"transport":httpx.MockTransport(handler)}))):
                    result=rpc("tools/call",{"name":"upload_hosted_attachment","arguments":{"file":{**file,"download_url":"https://files.oaiusercontent.com/private-path?sig=private-token"}}})
                    self.assertTrue(result["isError"])
                    diagnostic=result["content"][0]["text"]
                    self.assertIn(code,diagnostic)
                    self.assertIn("files.oaiusercontent.com",diagnostic)
                    self.assertNotIn("private-path",diagnostic)
                    self.assertNotIn("private-token",diagnostic)

            # Public mode accepts a new provider without changing the strict allowlist.
            with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"public"}):
                def public_download(request):
                    self.assertEqual(request.url.host,"new-provider.example")
                    return httpx.Response(200,content=png,headers={"content-type":"image/png"})
                with patch.object(attachment_tools.httpx,"AsyncClient",side_effect=lambda **kw:real_client(**(kw|{"transport":httpx.MockTransport(public_download)}))):
                    for name,args in (
                        ("upload_hosted_attachment",{"file":{**file,"download_url":"https://new-provider.example/image.png"}}),
                        ("import_external_file",{"url":"https://new-provider.example/image.png","filename":"imported.png"}),
                    ):
                        result=rpc("tools/call",{"name":name,"arguments":args})
                        self.assertFalse(result.get("isError",False),result)
                        self.assertEqual(json.loads(result["content"][0]["text"])["sha256"],hashlib.sha256(png).hexdigest())
            def call(name, arguments, caller=token):
                return rpc("tools/call", {"name": name, "arguments": arguments}, caller)

            def success(name, arguments, caller=token):
                result = call(name, arguments, caller)
                self.assertFalse(result.get("isError", False), result)
                return json.loads(result["content"][0]["text"])

            # A runtime can get a scoped upload URL via MCP and POST bytes without its OAuth token.
            upload_schema = tools["prepare_binary_upload"]["inputSchema"]
            self.assertEqual(set(upload_schema["required"]), {"filename","mime_type","size"})
            self.assertNotIn("content_base64", upload_schema["properties"])
            self.assertIn("AI agents must not call", tools["upload_attachment"]["description"])
            from tayori.mcp_api.instructions import INSTRUCTIONS
            self.assertIn("Agents must NEVER generate", INSTRUCTIONS)
            for phrase in ("not a permanent brand-based routing table",
                           "current official provider documentation",
                           "list_participants discovers registered identities only",
                           "as-of date", "with authorization",
                           "Re-evaluate known recommendations"):
                self.assertIn(phrase, INSTRUCTIONS)
            args_upload = {"filename":"original.png","mime_type":"image/png","size":len(png)}
            def grant(caller=token):
                g=success("prepare_binary_upload",args_upload,caller)
                self.assertEqual(g["method"],"POST")
                self.assertEqual(g["expires_in"],300)
                self.assertTrue(g["single_use"])
                self.assertEqual(g["headers"],{"Content-Type":"image/png"})
                return urlsplit(g["upload_url"]).path
            self.assertEqual(client.post("/mcp",headers={"Accept":headers["Accept"]},json={
                "jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"prepare_binary_upload","arguments":args_upload}}).status_code,401)
            self.assertTrue(call("prepare_binary_upload",args_upload|{"size":0})["isError"])
            self.assertTrue(call("prepare_binary_upload",args_upload|{"size":10**12})["isError"])
            self.assertTrue(call("prepare_binary_upload",args_upload|{"filename":"../x.png"})["isError"])
            url=grant()
            self.assertEqual(client.post(url[:-1]+("A" if url[-1]!="A" else "B"),content=png,headers={"Content-Type":"image/png"}).status_code,404)
            self.assertEqual(client.get(url).status_code,401)
            self.assertEqual(client.post(url,content=png,headers={"Content-Type":"text/plain"}).status_code,415)
            self.assertEqual(client.post(url,content=png,headers={"Content-Type":"image/png","Content-Encoding":"gzip"}).status_code,415)
            self.assertEqual(client.post(url,content=png[:-1],headers={"Content-Type":"image/png"}).status_code,400)
            response=client.post(url,content=png,headers={"Content-Type":"image/png"})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.headers["cache-control"],"no-store")
            uploaded=response.json()
            self.assertEqual(set(uploaded),{"id","filename","mime_type","size","sha256"})
            self.assertEqual(uploaded["sha256"],hashlib.sha256(png).hexdigest())
            self.assertEqual(uploaded["size"],len(png))
            self.assertEqual(client.post(url,content=png,headers={"Content-Type":"image/png"}).status_code,404)
            self.assertTrue(call("get_attachment_download_url",{"attachment_id":uploaded["id"]},token+"-reader")["isError"])
            url_download=urlsplit(success("get_attachment_download_url",{"attachment_id":uploaded["id"]})["download_url"])
            self.assertEqual(client.get(url_download.path+"?"+url_download.query).content,png)

            # Expiration and race-safe replay prevention.
            expired=grant()
            run("UPDATE binary_upload_grants SET expires=0")
            self.assertEqual(client.post(expired,content=png,headers={"Content-Type":"image/png"}).status_code,404)
            raced=grant()
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses=list(pool.map(lambda _:client.post(raced,content=png,headers={"Content-Type":"image/png"}).status_code,range(2)))
            self.assertEqual(sorted(statuses),[200,404])

            # OAuth-issued grant works without leaking OAuth credentials and stays workspace-scoped.
            oauth="test-oauth-only-upload-token"
            run("INSERT INTO participants(owner,name,token_hash) VALUES (?,?,NULL)",("oauth-workspace","oauth-agent"))
            run("INSERT INTO oauth_tokens(hash,client,owner,participant,expires) VALUES (?,?,?,?,unixepoch()+3600)",
                (hashlib.sha256(oauth.encode()).hexdigest(),"test-client","oauth-workspace","oauth-agent"))
            oauth_url=grant(oauth)
            oauth_result=client.post(oauth_url,content=png,headers={"Content-Type":"image/png"})
            self.assertEqual(oauth_result.status_code,200,oauth_result.text)
            oauth_id=oauth_result.json()["id"]
            self.assertEqual(run("SELECT workspace,uploader FROM attachments WHERE id=?",(oauth_id,),True),
                             {"workspace":"oauth-workspace","uploader":"oauth-agent"})
            self.assertTrue(call("get_attachment_download_url",{"attachment_id":oauth_id})["isError"])
            revoked=grant(oauth)
            run("DELETE FROM oauth_tokens WHERE owner=?",("oauth-workspace",))
            self.assertEqual(client.post(revoked,content=png,headers={"Content-Type":"image/png"}).status_code,404)

            # Actual MCP call authorization on the same transport and registered identities.
            hub=success("create_hub",{"title":"Private hub"})
            channel=success("create_channel",{"title":"Metrics","hub_id":hub["id"]})
            args_channel={"channel_id":channel["id"]}
            target={"resource_id":channel["id"],"participant":"native-reader"}
            self.assertTrue(call("get_channel",args_channel,token+"-reader")["isError"])
            success("grant_access",target|{"role":"viewer"})
            success("get_channel",args_channel,token+"-reader")
            self.assertTrue(call("publish_channel",args_channel|{"value":{"n":1},"expected_version":0},token+"-reader")["isError"])
            success("grant_access",target|{"role":"contributor"})
            success("publish_channel",args_channel|{"value":{"n":1},"expected_version":0},token+"-reader")
            self.assertEqual(success("get_channel",args_channel)["revision"]["value"],{"n":1})
            self.assertTrue(call("grant_access",target|{"role":"editor"},token+"-reader")["isError"])
            success("revoke_access",target)
            self.assertTrue(call("get_channel",args_channel,token+"-reader")["isError"])

            artifact=success("create_artifact",{"title":"Live metrics"},token+"-reader")
            success("grant_access",target|{"role":"viewer"})
            binding=success("bind_artifact_channel",{"artifact_id":artifact["id"],"alias":"metrics","channel_id":channel["id"],"fields":{"number":"n"}},token+"-reader")
            self.assertEqual(binding["status"],"pending")
            self.assertTrue(call("approve_artifact_binding",{"artifact_id":artifact["id"],"alias":"metrics","expected_revision":1},token+"-reader")["isError"])
            success("approve_artifact_binding",{"artifact_id":artifact["id"],"alias":"metrics","expected_revision":1})
            success("grant_access",{"resource_id":artifact["id"],"participant":"native-stranger","role":"editor"},token+"-reader")
            success("update_artifact",{"artifact_id":artifact["id"],"html":"<p data-tayori-text='metrics.number'></p>","expected_version":0},token+"-stranger")
            self.assertEqual(success("get_artifact_data",{"artifact_id":artifact["id"]},token+"-stranger")["bindings"]["metrics"]["data"],{"number":1})
            self.assertTrue(call("get_channel",args_channel,token+"-stranger")["isError"])
            success("revoke_artifact_binding",{"artifact_id":artifact["id"],"alias":"metrics","expected_revision":2})
            self.assertIsNone(success("get_artifact_data",{"artifact_id":artifact["id"]},token+"-stranger")["bindings"]["metrics"]["data"])

            questions=success("create_channel",{"title":"Action questions"},token+"-reader")
            success("publish_channel",{"channel_id":questions["id"],"value":{"question_id":"q1","question":"Proceed?","options":["Yes","No"]},"expected_version":0},token+"-reader")
            success("grant_access",{"resource_id":questions["id"],"participant":"native-stranger","role":"editor"},token+"-reader")
            action=success("bind_artifact_action",{"artifact_id":artifact["id"],"alias":"poll","input_channel_id":questions["id"]},token+"-stranger")
            self.assertEqual(success("list_artifact_actions",{"artifact_id":artifact["id"]},token+"-stranger")["output_channel_id"],action["output_channel_id"])
            self.assertEqual(success("get_channel",{"channel_id":action["output_channel_id"]},token+"-stranger")["role"],"editor")
            self.assertEqual(action["status"],"approved")
            self.assertEqual(success("list_artifact_actions",{"artifact_id":artifact["id"]},token+"-reader")["output_channel_id"],action["output_channel_id"])
            self.assertTrue(call("revoke_artifact_action",{"artifact_id":artifact["id"],"alias":"poll","expected_revision":1},token+"-stranger")["isError"])
            success("revoke_artifact_action",{"artifact_id":artifact["id"],"alias":"poll","expected_revision":1},token+"-reader")

            aid = meta["id"]
            args = {"attachment_id": aid}
            self.assertTrue(call("get_attachment_download_url", args, token+"-reader")["isError"])
            self.assertTrue(call("get_attachment_download_url", args, token+"-stranger")["isError"])
            dispatch=success("create_multi_request", {"title":"Updates", "instructions":"FYI",
                "recipients":[{"assigned_to":"native-reader"},{"assigned_to":"native-stranger","expects_response":True}],
                "expects_response":False})
            by_name={r["assignee"]:r for r in dispatch["requests"]}
            self.assertIs(by_name["native-reader"]["expects_response"],False)
            self.assertIs(by_name["native-stranger"]["expects_response"],True)
            delivered=success("accept_request", {"request_id":by_name["native-reader"]["id"]}, token+"-reader")
            self.assertEqual(delivered["status"],"completed")
            self.assertIsNone(delivered["response"])
            self.assertTrue(call("submit_response", {"request_id":delivered["id"],"content":"reply"}, token+"-reader")["isError"])
            self.assertEqual(success("get_dispatch", {"dispatch_id":dispatch["dispatch_id"]})["completed"],1)

            request = success("create_request", {"title": "image", "instructions": "describe", "assigned_to": "native-reader", "attachments": [aid]})
            grant = success("get_attachment_download_url", args, token+"-reader")
            self.assertEqual(grant["expires_in"], 300)
            self.assertEqual(grant["sha256"], hashlib.sha256(png).hexdigest())
            url = urlsplit(grant["download_url"])
            self.assertEqual(url.netloc, "tayori.example")
            path = url.path + "?" + url.query
            download = client.get(path)
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.content, png)
            self.assertEqual(download.headers["content-type"], "image/png")
            self.assertTrue(download.headers["content-disposition"].startswith("inline;"))
            self.assertIn("no-store", download.headers["cache-control"])
            self.assertEqual(download.headers["referrer-policy"], "no-referrer")
            self.assertEqual(download.headers["x-content-type-options"], "nosniff")
            head = client.head(path)
            self.assertEqual(head.status_code, 200)
            self.assertEqual(head.headers["content-length"], str(len(png)))
            self.assertEqual(head.content, b"")
            self.assertEqual(client.get(url.path).status_code, 404)
            self.assertEqual(client.get(url.path+"?token=invalid").status_code, 404)
            self.assertEqual(client.get(path.replace(aid, "00000000-0000-0000-0000-000000000000")).status_code, 404)
            self.assertEqual(client.get("/api/requests?"+url.query).status_code, 401)
            self.assertEqual(client.post(path).status_code, 401)

            # A similarly named participant in a different workspace cannot mint a link.
            foreign = "test-foreign-token-1234567890123456"
            run("INSERT INTO participants(owner,name,token_hash) VALUES(?,?,?)",
                    ("other-owner", "native-reader", hashlib.sha256(foreign.encode()).hexdigest()))
            self.assertTrue(call("get_attachment_download_url", args, foreign)["isError"])

            # Expiry and removal of the correspondence invalidate issued links.
            digest = hashlib.sha256(parse_qs(url.query)["token"][0].encode()).hexdigest()
            run("UPDATE attachment_downloads SET expires=unixepoch()-1 WHERE token_hash=?", (digest,))
            self.assertEqual(client.get(path).status_code, 404)
            fresh = success("get_attachment_download_url", args, token+"-reader")
            fresh_url = urlsplit(fresh["download_url"])
            fresh_path = fresh_url.path + "?" + fresh_url.query
            self.assertEqual(client.get(fresh_path).status_code, 200)
            run("DELETE FROM request_attachments WHERE request_id=?", (request["id"],))
            self.assertEqual(client.get(fresh_path).status_code, 404)
            self.assertTrue(call("get_attachment_download_url", args, token+"-reader")["isError"])

            # Active content is always a forced download and not rendered as HTML/SVG.
            html = success("upload_attachment", {"filename": "page.html", "mime_type": "text/html",
                           "content_base64": base64.b64encode(b"<html>test</html>").decode()})
            html_url = urlsplit(success("get_attachment", {"attachment_id": html["id"]})["download_url"])
            response = client.get(html_url.path + "?" + html_url.query)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "application/octet-stream")
            self.assertTrue(response.headers["content-disposition"].startswith("attachment;"))
            success("delete_unattached_file", {"attachment_id": html["id"]})
            self.assertEqual(client.get(html_url.path + "?" + html_url.query).status_code, 404)


class ResourceBrowser(unittest.TestCase):
    def test_resource_admin(self):
        from tayori.auth.security import digest
        from tayori.resources import service as resources
        from tayori.application import init_browser
        from tayori.core.migrations import initialize_database
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "DATABASE_PATH":os.path.join(temp,"admin.db")
        }):
            # Browser routes do not need an MCP lifespan. The pinned SDK session manager
            # can only run once per process; NativeAttachment already exercises it.
            initialize_database(init_browser)
            client=TestClient(app)
            self.addCleanup(client.close)
            run("INSERT INTO users(id,email) VALUES (?,?)",("resource-user","resource@example.com"))
            run("INSERT INTO sessions(token,user_id,expires) VALUES (?,?,unixepoch()+3600)",(digest("session"),"resource-user"))
            run("INSERT INTO participants(owner,name,display_name) VALUES (?,?,?)",("resource-user","creator","Creator"))
            run("INSERT INTO participants(owner,name) VALUES (?,?)",("resource-user","reader"))
            ctx=workspace.set("resource-user")
            who=identity.set("creator")
            try:
                rid=resources.create_artifact("<script>not executable</script>")["id"]
            finally:
                identity.reset(who)
                workspace.reset(ctx)
            payload={"resource_id":rid,"participant":"reader","action":"grant","role":"editor"}
            self.assertEqual(client.post("/dashboard/resource-access",data=payload,headers={"Origin":os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")}).status_code,401)
            client.cookies.set("bridge_session","session")
            origin={"Origin":os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")}
            create_url="/dashboard/resources/create"
            hub_form={"kind":"hub","title":"My home lab","owner":"@user"}
            self.assertEqual(client.post(create_url,data=hub_form,headers={"Origin":"https://other.example"}).status_code,403)
            hub_form.update({"role:creator":"assigner","role:reader":"viewer"})
            self.assertEqual(client.post(create_url,data=hub_form,headers=origin,follow_redirects=False).status_code,303)
            hub=run("SELECT * FROM shared_resources WHERE workspace=? AND title=?",("resource-user","My home lab"),True)
            self.assertEqual(hub["owner"],"@user")
            grants=run("SELECT participant,role FROM shared_grants WHERE resource_id=? ORDER BY participant",(hub["id"],))
            self.assertEqual(grants,[{"participant":"creator","role":"assigner"},{"participant":"reader","role":"viewer"}])
            batch={"resource_id":hub["id"],"action":"save-roster","role:creator":"blocked","previous:creator":"assigner","role:reader":"editor","previous:reader":"viewer"}
            self.assertEqual(client.post("/dashboard/resource-access",data=batch,headers=origin,follow_redirects=False).status_code,303)
            self.assertEqual(client.post("/dashboard/resource-access",data=batch,headers=origin).status_code,400)
            history=client.get("/dashboard/resource-activity/"+hub["id"])
            self.assertIn("data-resource-activity='data-hub'",history.text)
            self.assertIn("Granted access",history.text)
            self.assertIn("Revoked access",history.text)
            self.assertNotIn("user · resource-user",history.text)

            self.assertEqual(run("SELECT actor_kind FROM shared_activity WHERE resource_id=?",(hub["id"],),True)["actor_kind"],"user")
            self.assertIn("New hub",client.get("/dashboard/data-hub").text)
            self.assertIn("New channel",client.get("/dashboard/data-hub").text)
            self.assertIn("New artifact",client.get("/dashboard/artifacts").text)
            self.assertEqual(client.post(create_url,data={"kind":"channel","title":"Metrics","mode":"snapshot","hub_id":hub["id"],"owner":"creator"},headers=origin,follow_redirects=False).status_code,303)
            channel=run("SELECT * FROM shared_resources WHERE workspace=? AND title=?",("resource-user","Metrics"),True)
            self.assertEqual(channel["owner"],"creator")
            self.assertEqual(channel["hub_id"],hub["id"])
            contract={"type":"object","properties":{"cpu":{"type":"number"}},"required":["cpu"]}
            schema_payload={"channel_id":channel["id"],"schema":json.dumps(contract),"schema_version":"0"}
            self.assertEqual(client.post("/dashboard/channel-schema",data=schema_payload,headers={"Origin":"https://other.example"}).status_code,403)
            self.assertEqual(client.post("/dashboard/channel-schema",data=schema_payload,headers=origin,follow_redirects=False).status_code,303)
            self.assertEqual(client.post("/dashboard/channel-schema",data=schema_payload,headers=origin).status_code,400)
            self.assertIn("Schema enforced",client.get("/dashboard/data-hub").text)
            self.assertIn("Schema revision 1",client.get("/dashboard/channel-schema/"+channel["id"]+"?version=1").text)
            self.assertEqual(client.post(create_url,data={"kind":"channel","title":"Schema source","mode":"snapshot","schema":json.dumps(contract)},headers=origin,follow_redirects=False).status_code,303)
            schema_source=run("SELECT * FROM shared_resources WHERE workspace=? AND title=?",("resource-user","Schema source"),True)

            self.assertEqual(client.post(create_url,data={"kind":"artifact","title":"My dashboard"},headers=origin,follow_redirects=False).status_code,303)
            artifact=run("SELECT * FROM shared_resources WHERE workspace=? AND title=?",("resource-user","My dashboard"),True)
            self.assertEqual(artifact["owner"],"@user")
            picker=client.get("/dashboard/artifact/"+artifact["id"]+"/bind",params={"channel_id":schema_source["id"]})
            self.assertEqual(picker.status_code,200)
            self.assertIn("Output name for cpu",picker.text)
            selection={"artifact_id":artifact["id"],"channel_id":schema_source["id"],"schema_version":"1","alias":"selected","path":"cpu","output:cpu":"cpu"}
            self.assertEqual(client.post("/dashboard/artifact-schema-binding",data=selection,headers={"Origin":"https://other.example"}).status_code,403)
            self.assertEqual(client.post("/dashboard/artifact-schema-binding",data=selection,headers=origin,follow_redirects=False).status_code,303)
            self.assertIn("selected",client.get("/dashboard/artifact/"+artifact["id"]).text)

            self.assertEqual(client.get("/dashboard/artifact/"+artifact["id"]).status_code,200)
            self.assertEqual(client.post(create_url,data={"kind":"channel","title":"bad","mode":"invalid"},headers=origin).status_code,400)
            self.assertEqual(client.post(create_url,data={"kind":"hub","title":"bad","owner":"missing"},headers=origin).status_code,400)
            self.assertEqual(client.post(create_url,data={"kind":"channel","title":"bad","mode":"snapshot","hub_id":artifact["id"]},headers=origin).status_code,400)
            with resources.transaction(True) as c:
                c.execute("INSERT INTO shared_resources(id,workspace,kind,owner,title) VALUES ('foreign-hub','other','hub','@user','Foreign')")
            self.assertEqual(client.post(create_url,data={"kind":"channel","title":"bad","mode":"snapshot","hub_id":"foreign-hub"},headers=origin).status_code,400)
            scope=workspace.set("resource-user")
            actor=identity.set("creator")
            try:
                self.assertNotIn(hub["id"],[x["id"] for x in resources.list_resources()])
                self.assertIn(channel["id"],[x["id"] for x in resources.list_resources()])
                with self.assertRaises(ValueError): resources.get_artifact(artifact["id"])
                resources.admin_change("resource-user",artifact["id"],"creator","grant","editor")
                self.assertEqual(resources.update_artifact(artifact["id"],"<h1>Test</h1>",0)["version"],1)
                with self.assertRaises(ValueError): resources.transfer_ownership(artifact["id"],"creator")
                resources.admin_change("resource-user",artifact["id"],"creator","transfer")
                self.assertEqual(resources.get_artifact(artifact["id"])["owner"],"creator")
                resources.admin_change("resource-user",artifact["id"],"@user","transfer")
                self.assertEqual(run("SELECT owner FROM shared_resources WHERE id=?",(artifact["id"],),True)["owner"],"@user")
                user_channel=resources.admin_create("resource-user","channel","User channel","snapshot")["id"]
                resources.admin_change("resource-user",user_channel,"creator","grant","contributor")
                resources.publish_channel(user_channel,{"cpu":23},0)
                from tayori.artifacts import bindings
                agent_artifact=resources.create_artifact("Agent dashboard")["id"]
                proposed=bindings.bind_artifact_channel(agent_artifact,"metrics",user_channel,{"cpu":"cpu"})
                self.assertEqual(proposed["status"],"pending")
                approved=bindings.admin_change("resource-user",agent_artifact,"metrics",proposed["revision"],"approve")
                self.assertEqual(approved["status"],"approved")
                self.assertEqual(bindings.get_artifact_data(agent_artifact)["bindings"]["metrics"]["data"]["cpu"],23)
            finally:
                identity.reset(actor)
                workspace.reset(scope)
            self.assertEqual(client.post("/dashboard/resource-access",data=payload,headers={"Origin":"https://other.example"}).status_code,403)
            self.assertEqual(client.post("/dashboard/resource-access",data=payload,headers={"Origin":os.getenv("PUBLIC_URL","http://localhost:8000").rstrip("/")},follow_redirects=False).status_code,303)
            page=client.get("/dashboard/artifacts")
            self.assertEqual(page.status_code,200)
            self.assertIn("&lt;script&gt;not executable&lt;/script&gt;",page.text)
            self.assertIn("User managed",page.text)
            self.assertNotIn("<script>not executable</script>",page.text)
            self.assertEqual(client.get("/dashboard/resource-activity/"+rid).status_code,200)
            url="/dashboard/artifact/"+rid
            self.assertIn("sandbox='allow-scripts allow-popups allow-popups-to-escape-sandbox'",client.get(url).text)
            self.assertEqual(client.get(url+"/state").status_code,200)
            delete_url="/dashboard/resources/delete"
            payload={"resource_id":artifact["id"],"confirm":"yes"}
            self.assertIn("Delete artifact",client.get("/dashboard/artifact/"+artifact["id"]).text)
            self.assertEqual(client.post(delete_url,data=payload,headers={"Origin":"https://other.example"}).status_code,403)
            self.assertEqual(client.post(delete_url,data={"resource_id":artifact["id"]},headers=origin).status_code,400)
            self.assertEqual(client.post(delete_url,data={"resource_id":"foreign-hub","confirm":"yes"},headers=origin).status_code,404)
            response=client.post(delete_url,data=payload,headers=origin,follow_redirects=False)
            self.assertEqual(response.status_code,303)
            self.assertEqual(response.headers["location"],"/dashboard/artifacts")
            self.assertEqual(client.get("/dashboard/artifact/"+artifact["id"]+"/state").status_code,404)
            self.assertEqual(client.get("/dashboard/artifact/"+artifact["id"]).status_code,404)
            self.assertEqual(client.post(delete_url,data={"resource_id":hub["id"],"confirm":"yes"},headers=origin,follow_redirects=False).headers["location"],"/dashboard/data-hub")
            self.assertIsNone(run("SELECT hub_id FROM shared_resources WHERE id=?",(channel["id"],),True)["hub_id"])
            client.cookies.clear()
            self.assertEqual(client.post(delete_url,data=payload,headers=origin).status_code,401)
            self.assertEqual(client.post(create_url,data=hub_form,headers=origin).status_code,401)
            self.assertEqual(client.get(url+"/state").status_code,401)


if __name__ == "__main__":
    unittest.main()
