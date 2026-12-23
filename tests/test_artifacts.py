"""Projection consent, collaboration, rendering boundary and conditional refresh."""
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as r
from tayori.artifacts import bindings as b, renderer, web, images, thumbnails
from tayori.attachments.storage import store_attachment, attachment_access, delete_unattached_file
from tayori.attachments.service import get_attachment_download_urls
import base64
from tayori.web.views import page

class Artifacts(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp.name,"test.db")})
        env.start()
        self.addCleanup(env.stop)
        initialize_database(lambda c:None)
        initialize_database(lambda c:None)
        for scope in ("alice","bob"):
            for name in ("creator","producer","editor","viewer"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",(scope,name))
        self.addCleanup(workspace.reset,workspace.set("alice"))
        self.addCleanup(identity.reset,identity.set("creator"))
        self.a=r.create_artifact("Dashboard")["id"]
        identity.set("producer")
        self.ch=r.create_channel("Metrics")["id"]
        r.publish_channel(self.ch,{"system":{"cpu":25,"secret":"private"},"secret":"never share"},0)
        r.grant_access(self.ch,"creator","viewer")
        identity.set("creator")

    def propose(self):
        return b.bind_artifact_channel(self.a,"metrics",self.ch,{"cpu":"system.cpu"})

    def approve(self):
        identity.set("producer")
        return b.approve_artifact_binding(self.a,"metrics",1)

    def test_thumbnail_manifest_and_route_authorization(self):
        public="https://cdn.example.test/one.png"
        live="https://cdn.example.test/two.png"
        private="https://cdn.example.test/not-projected.png"
        identity.set("producer")
        r.publish_channel(self.ch,{"url":live,"private":private},1)
        identity.set("creator")
        b.bind_artifact_channel(self.a,"photos",self.ch,{"url":"url"})
        source=f'<img data-tayori-thumbnail="{public}"><img data-tayori-thumbnail-field="photos.url"><img src="{private}"><script><img data-tayori-thumbnail="{private}"></script>'
        r.update_artifact(self.a,source,0)
        app=FastAPI()
        current={"id":"alice"}
        web.install(app,lambda request:current if current else None,lambda request:None,page)
        client=TestClient(app)
        path=f"/dashboard/artifact/{self.a}"
        self.assertEqual(set(client.get(path+"/state").json()["thumbnails"]),{public})
        identity.set("producer")
        b.approve_artifact_binding(self.a,"photos",1)
        refs=client.get(path+"/state").json()["thumbnails"]
        self.assertEqual(set(refs),{public,live})
        png=b"\x89PNG\r\n\x1a\nexample"
        with patch.object(thumbnails,"fetch_preview",return_value=(png,"image/png")) as fetch:
            self.assertEqual(client.get(path+"/thumbnail/"+refs[live]).content,png)
            response=client.get(path+"/thumbnail/"+refs[live])
            self.assertEqual(response.headers["cache-control"],"no-store")
            self.assertEqual(response.headers["content-type"],"image/png")
            self.assertEqual(fetch.await_count,1)
            self.assertEqual(client.get(path+"/thumbnail/"+"0"*64).status_code,404)
            current["id"]="bob"
            self.assertEqual(client.get(path+"/thumbnail/"+refs[live]).status_code,404)
            current["id"]="alice"
            b.revoke_artifact_binding(self.a,"photos",2)
            self.assertEqual(client.get(path+"/thumbnail/"+refs[live]).status_code,404)
            identity.set("creator")
            r.update_artifact(self.a,"<p>Removed</p>",1)
            self.assertEqual(client.get(path+"/thumbnail/"+refs[public]).status_code,404)
            current.clear()
            self.assertEqual(client.get(path+"/thumbnail/"+refs[live]).status_code,401)

    def test_thumbnail_collection_and_policy(self):
        source='<div data-tayori-repeat="photos.items"><template><img data-tayori-thumbnail-field="item.url"></template></div><img data-tayori-thumbnail="file:///etc/passwd"><img data-tayori-thumbnail="http://foo.test/"><img data-tayori-thumbnail-field="unapproved.url">'
        urls=[f"https://cdn.example.test/{i}.png" for i in range(25)]
        data={"photos":{"status":"ready","data":{"items":[{"url":u} for u in urls]}},"unapproved":{"status":"unavailable","data":{"url":"https://private.test/a.png"}}}
        with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"public"}):
            self.assertEqual(set(thumbnails.manifest(source,data)),set(urls[:20]))
        with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"strict","HOSTED_FILE_DOMAINS":"other.test"}):
            self.assertEqual(thumbnails.manifest(source,data),{})
        with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"trusted"}):
            self.assertEqual(thumbnails.public_mode(),"public")
        self.assertIn("img-src blob:",renderer.document(source))
        self.assertIn("connect-src &#x27;none&#x27;",renderer.document(source))

    def test_schema_binding_discovery_and_compatibility(self):
        schema={"type":"object","properties":{"system":{"type":"object","properties":{"cpu":{"type":"number"},"secret":{"type":"string"}}}}}
        identity.set("producer")
        r.set_channel_schema(self.ch,schema,0)
        identity.set("creator")
        self.assertEqual(r.get_channel_schema(self.ch)["bindable_fields"],{"system.cpu":["number"],"system.secret":["string"]})
        with self.assertRaisesRegex(ValueError,"declared scalar"):
            b.bind_artifact_channel(self.a,"invalid",self.ch,{"x":"system"})
        self.assertEqual(self.propose()["status"],"pending")
        self.assertEqual(self.approve()["output_types"],{"cpu":["number"]})
        identity.set("producer")
        with self.assertRaisesRegex(ValueError,"declared scalar"):
            r.set_channel_schema(self.ch,{"type":"object","properties":{}},1)
        with self.assertRaisesRegex(ValueError,"alter the type"):
            r.set_channel_schema(self.ch,{"type":"object","properties":{"system":{"type":"object","properties":{"cpu":{"type":"integer"}}}}},1)
        r.publish_channel(self.ch,{"system":{"cpu":73,"secret":"private"}},1)
        identity.set("creator")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"],{"cpu":73})
        r.grant_access(self.a,"viewer","viewer")
        identity.set("viewer")
        with self.assertRaises(ValueError): r.get_channel_schema(self.ch)
        description=b.list_artifact_bindings(artifact_id=self.a)[0]
        self.assertEqual(description["output_types"],{"cpu":["number"]})
        self.assertNotIn("fields",description)

    def test_user_schema_binding_picker(self):
        schema={"type":"object","properties":{"cpu":{"type":"number"}}}
        ch=r.admin_create("alice","channel","User metrics","snapshot",schema=schema)["id"]
        a=r.admin_create("alice","artifact","User artifact")["id"]
        r.admin_change("alice",ch,"producer","grant","contributor")
        r.admin_change("alice",a,"viewer","grant","viewer")
        self.assertEqual(b.admin_schema_sources("alice",a)[0]["fields"],{"cpu":["number"]})
        with self.assertRaises(ValueError): b.admin_bind_schema("alice",a,ch,"metrics",{"cpu":"cpu"},0)
        with self.assertRaises(ValueError): b.admin_bind_schema("alice",a,self.ch,"metrics",{"cpu":"cpu"},1)
        self.assertEqual(b.admin_bind_schema("alice",a,ch,"metrics",{"cpu":"cpu"},1)["status"],"approved")
        identity.set("producer")
        r.publish_channel(ch,{"cpu":81},0)
        identity.set("viewer")
        self.assertEqual(b.get_artifact_data(a)["bindings"]["metrics"]["data"],{"cpu":81})
        with self.assertRaises(ValueError): r.get_channel_schema(ch)

    def test_consent_and_collaboration(self):
        r.grant_access(self.a,"editor","editor")
        r.grant_access(self.a,"viewer","viewer")
        self.assertEqual(self.propose()["status"],"pending")
        self.assertIsNone(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"])
        with self.assertRaises(ValueError): b.approve_artifact_binding(self.a,"metrics",1)
        identity.set("editor")
        with self.assertRaises(ValueError): b.bind_artifact_channel(self.a,"other",self.ch,{"x":"secret"})
        r.update_artifact(self.a,'<p data-tayori-text="metrics.cpu"></p>',0)
        identity.set("producer")
        proposals=b.list_artifact_bindings(channel_id=self.ch)
        self.assertEqual(proposals[0]["fields"],{"cpu":"system.cpu"})
        with self.assertRaises(ValueError): b.approve_artifact_binding(self.a,"metrics",0)
        self.assertEqual(self.approve()["status"],"approved")
        identity.set("viewer")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"],{"cpu":25})
        self.assertNotIn("channel_id",b.list_artifact_bindings(artifact_id=self.a)[0])
        with self.assertRaises(ValueError): r.get_channel(self.ch)
        with self.assertRaises(ValueError): r.update_artifact(self.a,"wrong",1)
        identity.set("creator")
        with self.assertRaises(ValueError): r.update_artifact(self.a,"stale",0)
        r.update_artifact(self.a,"<h1>New layout</h1>",1)
        identity.set("producer")
        r.publish_channel(self.ch,{"system":{"cpu":88,"secret":"new secret"}},1)
        identity.set("viewer")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"],{"cpu":88})
        self.assertEqual(r.get_artifact(self.a)["version"],2)
        workspace.set("bob")
        with self.assertRaises(ValueError): b.get_artifact_data(self.a)

    def test_revocation_and_owner_transfer(self):
        self.propose()
        self.approve()
        r.revoke_access(self.ch,"creator")
        r.grant_access(self.ch,"creator","viewer")
        identity.set("creator")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["metrics"]["status"],"unavailable")
        renewed=b.bind_artifact_channel(self.a,"metrics",self.ch,{"cpu":"system.cpu"},expected_revision=3)
        identity.set("producer")
        b.approve_artifact_binding(self.a,"metrics",renewed["revision"])
        identity.set("creator")
        r.transfer_ownership(self.a,"editor")
        identity.set("editor")
        self.assertIsNone(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"])
        identity.set("producer")
        r.grant_access(self.ch,"editor","viewer")
        identity.set("editor")
        self.assertIsNone(b.get_artifact_data(self.a)["bindings"]["metrics"]["data"])

    def test_collection_and_admin_override(self):
        col=r.create_channel("Badminton","collection")["id"]
        r.publish_channel_records(col,{"1":{"title":"Event 1","private":"no"},"2":{"title":"Event 2","private":"no"}},"batch1")
        q=b.bind_artifact_channel(self.a,"events",col,{"title":"title"},record_limit=1)
        self.assertEqual(q["status"],"approved")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["events"]["data"],{"items":[{"title":"Event 2"}]})
        r.publish_channel_records(col,{"1":{"title":"Event 1 revised"}},"batch2")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["events"]["data"],{"items":[{"title":"Event 1 revised"}]})
        b.admin_change("alice",self.a,"events",1,"revoke")
        self.assertEqual(b.get_artifact_data(self.a)["bindings"]["events"]["data"],None)
        with self.assertRaises(ValueError): b.bind_artifact_channel(self.a,"events",col,{"title":"title"},expected_revision=2)
        b.admin_change("alice",self.a,"events",2,"unlock")
        self.assertEqual(b.bind_artifact_channel(self.a,"events",col,{"title":"title"},expected_revision=3)["status"],"approved")

    def test_sanitizer(self):
        doc=renderer.document('''<style>p{color:red}</style><script>alert(9)</script><iframe src="https://evil.test"></iframe>
        <img src="https://evil.test/x" onerror="alert(1)"><img src="data:image/png;base64,AAAA" onload="alert(2)">
        <meta http-equiv="refresh" content="0;url=https://evil.test"><a href="javascript:alert(3)">link</a>
        <svg><script>alert(4)</script></svg><p onclick="alert(5)" data-tayori-text="metrics.cpu">safe</p>''')
        self.assertNotIn("evil.test",doc)
        self.assertNotIn("alert(",doc)
        self.assertNotIn("onclick",doc)
        self.assertNotIn("data:image",doc)
        self.assertNotIn("http-equiv=\"refresh",doc)
        self.assertIn('data-tayori-text="metrics.cpu"',doc)
        self.assertIn("connect-src &#x27;none&#x27;",doc)
        self.assertEqual(doc.count("<script "),1)
        css=renderer.document(r'<style>@media(max-width:600px){p{color:red}}</style><style>p{background:u\72l(https://evil.test/x)}</style><p style="background:image-set(&quot;https://evil.test/y&quot; 1x)">test</p>')
        self.assertIn("@media(max-width:600px)",css)
        self.assertNotIn("evil.test",css)
        self.assertFalse(renderer.safe_css("@import /*comment*/ 'https://evil.test/x';"))
        self.assertFalse(renderer.safe_css("background:u/**/rl(https://evil.test/x)"))

    def test_anchor_sanitizer(self):
        doc=renderer.document('<a id="static" href="https://example.test/path?a=1&amp;b=2" target="_top" rel="opener" ping="https://evil.test/ping" download onclick="alert(1)">Source</a><a id="dynamic" href="https://fallback.test" data-tayori-href-field="recipes.url">Live</a><div href="https://evil.test">No</div>')
        self.assertIn('href="https://example.test/path?a=1&amp;b=2"',doc)
        self.assertIn('target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer"',doc)
        self.assertIn('data-tayori-href-field="recipes.url"',doc)
        for bad in ('target="_top"','rel="opener"','evil.test','fallback.test','onclick',' download'):
            self.assertNotIn(bad,doc)
        for url in ('javascript:alert(1)','file:///tmp/a','data:text/html,hello','//example.test','http://example.test','https://user:pass@example.test','https://example.test:0','https://example.test\\@evil.test','https:///bad',' https://example.test'):
            self.assertFalse(renderer.safe_link(url))
        self.assertTrue(renderer.safe_link("https://www.instagram.com/p/abc/"))
        self.assertIn("connect-src &#x27;none&#x27;",doc)

    def test_image_references_and_no_inline_binary(self):
        png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf0sAAAAASUVORK5CYII=")
        aid=store_attachment("chart.png","image/png",png)["id"]
        r.grant_access(self.a,"viewer","viewer")
        identity.set("viewer")
        with self.assertRaises(ValueError): get_attachment_download_urls([aid])
        with self.assertRaises(ValueError): images.link_artifact_image(self.a,aid)
        identity.set("creator")
        images.link_artifact_image(self.a,aid)
        with self.assertRaises(ValueError): delete_unattached_file(aid)
        with self.assertRaises(ValueError): r.update_artifact(self.a,'<img src="data:image/png;base64,AAAA">',0)
        r.update_artifact(self.a,f'<img data-tayori-image="{aid}" alt="Chart">',0)
        payload,_=web.state("alice",self.a,-1)
        self.assertEqual(payload["images"][0]["id"],aid)
        self.assertNotIn("data:image",payload["document"])
        self.assertIn("img-src blob:",payload["document"])
        ch=r.create_channel("Photos")["id"]
        with self.assertRaises(ValueError): r.publish_channel(ch,{"image":"data:image/png;base64,AAAA"},0)
        with self.assertRaises(ValueError): r.publish_channel(ch,{"image_base64":"AAAA"},0)
        with self.assertRaises(ValueError): r.publish_channel(ch,{"image":"A"*2048},0)
        r.publish_channel(ch,{"attachment_id":aid},0)
        identity.set("viewer")
        self.assertEqual(images.list_artifact_images(self.a)[0]["id"],aid)
        self.assertIn("download_url",get_attachment_download_urls([aid])[0])
        workspace.set("bob")
        with self.assertRaises(ValueError): get_attachment_download_urls([aid])
        workspace.set("alice")
        identity.set("creator")
        images.unlink_artifact_image(self.a,aid)
        identity.set("viewer")
        with self.assertRaises(ValueError): get_attachment_download_urls([aid])

    def test_editor_attachment_management_and_privacy(self):
        png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf0sAAAAASUVORK5CYII=")
        r.grant_access(self.a,"editor","editor")
        r.grant_access(self.a,"viewer","viewer")
        r.grant_access(self.a,"producer","contributor")
        other=r.create_artifact("Restricted source")["id"]
        original=store_attachment("private.png","image/png",png)["id"]
        images.link_artifact_image(other,original)
        r.grant_access(other,"editor","viewer")
        identity.set("editor")
        own=store_attachment("editor.png","image/png",png)["id"]
        self.assertEqual(images.link_artifact_image(self.a,own)["id"],own)
        self.assertEqual(images.link_artifact_image(self.a,own)["id"],own)
        r.update_artifact(self.a,f'<img data-tayori-image="{own}">',0)
        self.assertEqual(web.state("alice",self.a,-1)[0]["images"][0]["id"],own)
        # The editor can read the private image through the other artifact,
        # but cannot expand its audience.
        self.assertIn("download_url",get_attachment_download_urls([original])[0])
        with self.assertRaisesRegex(ValueError,"own uploads only"):
            images.link_artifact_image(self.a,original)
        with self.assertRaises(ValueError):
            images.link_artifact_image(self.a,store_attachment("not-image.txt","text/plain",b"text")["id"])
        for role in ("viewer","producer"):
            identity.set(role)
            foreign=store_attachment("own.png","image/png",png)["id"]
            with self.assertRaises(ValueError): images.link_artifact_image(self.a,foreign)
            with self.assertRaises(ValueError): images.unlink_artifact_image(self.a,own)
        identity.set("viewer")
        self.assertEqual(get_attachment_download_urls([own])[0]["id"],own)
        identity.set("editor")
        workspace.set("bob")
        with self.assertRaises(ValueError): images.link_artifact_image(self.a,own)
        workspace.set("alice")
        images.unlink_artifact_image(self.a,own)
        self.assertEqual(web.state("alice",self.a,-1)[0]["images"],[])
        self.assertEqual(get_attachment_download_urls([own])[0]["id"],own)
        identity.set("viewer")
        with self.assertRaises(ValueError): get_attachment_download_urls([own])
        identity.set("creator")
        # Owner authority is unchanged; editors can manage existing links.
        images.link_artifact_image(self.a,original)
        identity.set("editor")
        self.assertEqual(images.link_artifact_image(self.a,original)["id"],original)
        images.unlink_artifact_image(self.a,original)
        identity.set("creator")
        r.grant_access(self.a,"producer","assigner")
        identity.set("producer")
        assigned=store_attachment("assigner.png","image/png",png)["id"]
        images.link_artifact_image(self.a,assigned)
        images.unlink_artifact_image(self.a,assigned)
        identity.set("creator")
        r.revoke_access(self.a,"editor")
        identity.set("editor")
        with self.assertRaises(ValueError): images.link_artifact_image(self.a,own)

    def test_web_refresh(self):
        self.propose()
        self.approve()
        identity.set("creator")
        r.update_artifact(self.a,'<p data-tayori-text="metrics.cpu"></p>',0)
        app=FastAPI()
        def current(req): return {"id":req.cookies["user"]} if req.cookies.get("user") else None
        def origin(req):
            if req.headers.get("origin")!="http://testserver": raise HTTPException(403)
        web.install(app,current,origin,page)
        client=TestClient(app)
        self.addCleanup(client.close)
        url="/dashboard/artifact/"+self.a
        self.assertEqual(client.get(url+"/state").status_code,401)
        client.cookies.set("user","bob")
        self.assertEqual(client.get(url+"/state").status_code,404)
        client.cookies.set("user","alice")
        self.assertIn("sandbox='allow-scripts allow-popups allow-popups-to-escape-sandbox'",client.get(url).text)
        self.assertNotIn("allow-same-origin",client.get(url).text)
        self.assertNotIn("allow-top-navigation",client.get(url).text)
        initial=client.get(url+"/state")
        self.assertEqual(initial.json()["bindings"]["metrics"]["data"],{"cpu":25})
        self.assertIn("document",initial.json())
        self.assertNotIn("private",initial.text)
        self.assertEqual(client.get(url+"/state?known_version=1",headers={"If-None-Match":initial.headers["etag"]}).status_code,304)
        identity.set("producer")
        r.publish_channel(self.ch,{"system":{"cpu":40}},1)
        changed=client.get(url+"/state?known_version=1",headers={"If-None-Match":initial.headers["etag"]})
        self.assertEqual(changed.status_code,200)
        self.assertNotIn("document",changed.json())
        self.assertEqual(changed.json()["bindings"]["metrics"]["data"],{"cpu":40})
        payload={"artifact_id":self.a,"alias":"metrics","revision":2,"action":"revoke"}
        self.assertEqual(client.post("/dashboard/artifact-binding",data=payload).status_code,403)
        self.assertEqual(client.post("/dashboard/artifact-binding",data=payload,headers={"Origin":"http://testserver"},follow_redirects=False).status_code,303)
        self.assertIsNone(client.get(url+"/state?known_version=1").json()["bindings"]["metrics"]["data"])

class ThumbnailFetch(unittest.IsolatedAsyncioTestCase):
    async def test_cache_limits_and_expiry(self):
        url="https://cdn.example.test/cache.png"
        cache=__import__("collections").OrderedDict()
        with patch.object(thumbnails,"_cache",cache), patch.object(thumbnails,"CACHE_ENTRIES",2), patch.object(thumbnails,"CACHE_BYTES",4), patch.object(thumbnails,"fetch_preview",return_value=(b"abc","image/png")) as fetch:
            await thumbnails.preview("scope","a",url)
            await thumbnails.preview("scope","a",url)
            self.assertEqual(fetch.await_count,1)
            await thumbnails.preview("scope","b",url)
            self.assertEqual(len(cache),1)
            await thumbnails.preview("scope","a",url)
            self.assertEqual(fetch.await_count,3)
            # Expired values never survive a subsequent lookup.
            with patch.object(thumbnails.time,"monotonic",return_value=10**12):
                await thumbnails.preview("scope","a",url)
            self.assertEqual(fetch.await_count,4)

    async def test_raster_limits_and_redirect_policy(self):
        import httpx
        png=b"\x89PNG\r\n\x1a\nexample"
        responses=[]
        def handler(request):
            return responses.pop(0)
        transport=httpx.MockTransport(handler)
        with patch.dict(os.environ,{"HOSTED_FILE_POLICY":"public"}), patch.object(thumbnails,"PinnedTransport",return_value=transport) as pinned:
            responses.append(httpx.Response(200,headers={"content-type":"image/png"},stream=httpx.ByteStream(png)))
            self.assertEqual(await thumbnails.fetch_preview("https://cdn.example.test/image.png"),(png,"image/png"))
            pinned.assert_called_with("cdn.example.test","public")
            for response in (
                httpx.Response(200,headers={"content-type":"text/html"},stream=httpx.ByteStream(b"<html>")),
                httpx.Response(200,headers={"content-type":"image/png"},stream=httpx.ByteStream(b"<svg>")),
                httpx.Response(200,headers={"content-type":"image/png"},stream=httpx.ByteStream(png+b"x"*thumbnails.MAX_BYTES)),
                httpx.Response(302,headers={"location":"http://127.0.0.1/image.png"}),
            ):
                responses.append(response)
                with self.assertRaises(ValueError):
                    await thumbnails.fetch_preview("https://cdn.example.test/image.png")
            responses.extend([httpx.Response(302,headers={"location":"https://next.example.test/p.png"}),httpx.Response(200,headers={"content-type":"image/png"},stream=httpx.ByteStream(png))])
            self.assertEqual(await thumbnails.fetch_preview("https://cdn.example.test/image.png"),(png,"image/png"))
            pinned.assert_called_with("next.example.test","public")

if __name__=="__main__":
    unittest.main()
