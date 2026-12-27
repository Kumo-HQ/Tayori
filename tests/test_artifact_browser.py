"""Optional real Chromium smoke test: python -m unittest discover -s tests -p test_artifact_browser.py.

Requires Playwright and Chromium (CHROMIUM_EXECUTABLE can override /usr/bin/chromium).
"""
import os
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from fastapi import FastAPI
import uvicorn
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as r
from tayori.artifacts import web, bindings as b, images, actions, thumbnails
from tayori.attachments.storage import store_attachment
import base64
from tayori.web.views import page

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright=None

@unittest.skipUnless(sync_playwright and os.path.isfile(os.getenv("CHROMIUM_EXECUTABLE","/usr/bin/chromium")),"Playwright/Chromium not installed")
class LiveBrowser(unittest.TestCase):
    def test_live_view(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp,"browser.db")}):
            initialize_database(lambda c:None)
            for name in ("owner","editor","producer"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",("test",name))
            scope=workspace.set("test")
            who=identity.set("owner")
            sock=socket.socket()
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
            try:
                a=r.create_artifact("Home lab")["id"]
                ch=r.create_channel("Metrics",schema={"type":"object","properties":{"cpu":{"type":"number"},"label":{"type":"string"}},"required":["cpu","label"]})["id"]
                col=r.create_channel("Events","collection",schema={"type":"object","properties":{"title":{"type":"string"},"thumbnail_url":{"type":"string"},"permalink":{"type":"string"}},"required":["title"]})["id"]
                r.grant_access(a,"editor","editor")
                r.grant_access(ch,"producer","contributor")
                r.grant_access(col,"producer","contributor")
                b.bind_artifact_channel(a,"metrics",ch,{"cpu":"cpu","label":"label"})
                b.bind_artifact_channel(a,"events",col,{"title":"title","thumbnail_url":"thumbnail_url","permalink":"permalink"})
                source='''<style>
                .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px}
                .card{padding:20px;border:1px solid #7891aa55;border-radius:14px;background:#7891aa12}
                 .metric{font-size:36px;font-weight:700}
                </style><style>.remote{background-image:url("https://blocked.invalid/pixel")}</style><h1>Home lab</h1><div class="cards"><section class="card"><h2>CPU usage</h2>
                <span class="metric" id="cpu" data-tayori-text="metrics.cpu"></span>%
                <progress data-tayori-value="metrics.cpu" max="100"></progress><p id="label" data-tayori-text="metrics.label"></p></section>
                <section class="card"><h2>Recent events</h2><ul id="events" data-tayori-repeat="events.items"><template><li><span data-tayori-text="item.title"></span><a data-tayori-href-field="item.permalink">Source</a><img data-tayori-thumbnail-field="item.thumbnail_url" width="32" height="32" alt="Event preview"></li></template></ul></section></div>
                <script>parent.__unsafe=true</script><img src="https://blocked.invalid/image" onerror="parent.__unsafe=true"><div class="remote"></div>'''
                png=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf0sAAAAASUVORK5CYII=")
                aid=store_attachment("chart.png","image/png",png)["id"]
                images.link_artifact_image(a,aid)
                questions=r.create_channel("Questions")["id"]
                r.publish_channel(questions,{"question_id":"test-1","question":"Proceed?","options":["Yes","No"]},0)
                r.grant_access(questions,"editor","editor")
                identity.set("editor")
                action=actions.bind_artifact_action(a,"poll",questions)
                self.assertEqual(action["status"],"approved")
                identity.set("owner")
                source+='<div data-tayori-action="poll"></div>'
                source+='<a id="static-link" href="https://links.example.test/static">Static link</a><a id="unsafe-link" href="javascript:alert(1)">Unsafe</a>'
                source+=f'<img id="chart" data-tayori-image="{aid}" alt="Chart">'
                remote="https://cdn.example.test/preview.png"
                source+=f'<img id="remote-thumbnail" data-tayori-thumbnail="{remote}" width="80" height="80" alt="Public preview">'
                offscreen="https://cdn.example.test/offscreen.png"
                source+=f'<div style="margin-top:5000px"><img id="offscreen-thumbnail" data-tayori-thumbnail="{offscreen}" width="80" height="80"></div>'
                remote_fetch=patch.object(thumbnails,"fetch_preview",return_value=(png,"image/png"))
                mocked_fetch=remote_fetch.start()
                self.addCleanup(remote_fetch.stop)
                r.update_artifact(a,source,0)
                identity.set("producer")
                r.publish_channel(ch,{"cpu":23,"label":"<img src=x onerror=alert(1)>"},0)
                r.publish_channel_records(col,{"1":{"title":"First event","thumbnail_url":"https://cdn.example.test/one.png","permalink":"https://links.example.test/one"}},"batch1")
                app=FastAPI()
                web.install(app,lambda request:{"id":"test"},lambda request:None,page)
                from tayori.web.views import dashboard
                @app.get("/dashboard/{tab_name}")
                def dashboard_demo(tab_name):
                    return dashboard({"email":"user@example.test"},[
                        {"name":"owner","display_name":"Owner assistant","provider":"other","active":True}
                      ,{"name":"editor","display_name":"Editor assistant","provider":"other","active":True}
                    ],[],"http://localhost","",r.admin_resources("test"))
                @app.get("/dashboard/resource-activity/{rid}")
                def activity_demo(rid):
                    from tayori.web.resources import activity_page
                    with r.transaction() as c:
                        resource=r.resource(c,"test",rid)
                        events=[dict(x) for x in c.execute("SELECT * FROM shared_activity WHERE resource_id=? ORDER BY seq DESC",(rid,))]
                    return page(activity_page(resource,events),dashboard=True)
                server=uvicorn.Server(uvicorn.Config(app,log_level="critical",lifespan="off"))
                thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
                thread.start()
                try:
                    for _ in range(100):
                        if server.started: break
                        time.sleep(.05)
                    self.assertTrue(server.started)
                    with sync_playwright() as p:
                        browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE","/usr/bin/chromium"),args=["--no-sandbox"])
                        try:
                            screen=browser.new_page(viewport={"width":1200,"height":820})
                            external=[]
                            screen.on("request",lambda req:external.append(req.url) if "blocked.invalid" in req.url or "cdn.example.test" in req.url else None)
                            opened=[]
                            def handle_link(route):
                                opened.append(route.request.url)
                                route.fulfill(status=200,content_type="text/html",body="<h1>Source</h1>")
                            screen.context.route("https://links.example.test/**",handle_link)
                            screen.goto(f"http://127.0.0.1:{port}/dashboard/artifact/{a}")
                            frame=screen.frame_locator("#artifact-frame")
                            expect(frame.locator("#cpu")).to_have_text("23",timeout=10000)
                            expect(frame.locator("#events li a")).to_have_attribute("href","https://links.example.test/one")
                            expect(frame.locator("#static-link")).to_have_attribute("href","https://links.example.test/static")
                            self.assertEqual(frame.locator("#unsafe-link").get_attribute("href"),None)
                            self.assertEqual(opened,[])
                            for selector,destination in (("#static-link","https://links.example.test/static"),("#events li a","https://links.example.test/one")):
                                with screen.context.expect_page() as popup_info:
                                    frame.locator(selector).click()
                                popup=popup_info.value
                                popup.wait_for_url(destination,wait_until="domcontentloaded")
                                self.assertEqual(popup.url,destination)
                                self.assertTrue(popup.evaluate("window.opener === null"))
                                self.assertEqual(popup.evaluate("document.referrer"),"")
                                popup.close()
                            self.assertEqual(len(opened),2)
                            expect(frame.locator("#chart")).to_have_attribute("src",__import__("re").compile(r"^blob:"),timeout=10000)
                            frame.locator("#remote-thumbnail").scroll_into_view_if_needed()
                            expect(frame.locator("#remote-thumbnail")).to_have_js_property("naturalWidth",1,timeout=10000)
                            expect(frame.locator("#remote-thumbnail")).to_have_attribute("src",__import__("re").compile(r"^blob:"))
                            self.assertNotIn(offscreen,[call.args[0] for call in mocked_fetch.await_args_list])
                            frame.locator("#offscreen-thumbnail").scroll_into_view_if_needed()
                            expect(frame.locator("#offscreen-thumbnail")).to_have_js_property("naturalWidth",1,timeout=10000)
                            expect(frame.locator("#chart")).to_have_js_property("naturalWidth",1,timeout=10000)
                            expect(frame.locator("#cpu")).to_have_css("font-size","36px")
                            expect(frame.locator("#events li span")).to_have_text("First event")
                            frame.locator("#events li img").scroll_into_view_if_needed()
                            expect(frame.locator("#events li img")).to_have_js_property("naturalWidth",1,timeout=10000)
                            expect(frame.get_by_role("button",name="Yes",exact=True)).to_be_enabled()
                            dismissed_action=[]
                            def dismiss_action(dialog):
                                dialog.dismiss()
                                dismissed_action.append(True)
                            screen.once("dialog",dismiss_action)
                            frame.get_by_role("button",name="Yes",exact=True).click()
                            # Before attaching the next dialog handler, wait for the
                            # first dismissal, not merely the already-enabled button.
                            for _ in range(100):
                                if dismissed_action:break
                                screen.wait_for_timeout(50)
                            self.assertEqual(dismissed_action,[True])
                            expect(frame.get_by_role("button",name="Yes",exact=True)).to_be_enabled()
                            identity.set("owner")
                            self.assertEqual(r.list_channel_records(action["output_channel_id"])["records"],[])
                            dialogs=[]
                            def confirm(dialog):
                                dialogs.append(dialog.message)
                                dialog.accept()
                            screen.once("dialog",confirm)
                            frame.get_by_role("button",name="Yes",exact=True).click()
                            expect(frame.get_by_role("button",name="Yes",exact=True)).to_be_disabled(timeout=10000)
                            self.assertIn("Proceed?",dialogs[0])
                            self.assertIn("Answer: Yes",dialogs[0])
                            record=r.list_channel_records(action["output_channel_id"])["records"][0]["value"]
                            self.assertEqual((record["question_id"],record["answer"]),("test-1","Yes"))
                            identity.set("producer")
                            expect(frame.locator("#label")).to_have_text("<img src=x onerror=alert(1)>")
                            self.assertEqual(frame.locator("#label img").count(),0)
                            self.assertIsNone(screen.evaluate("window.__unsafe"))
                            self.assertEqual(frame.locator("body").evaluate("el=>window.origin"),"null")
                            frame.locator("body").evaluate("el=>window.__sameDocument=true")
                            screen.get_by_role("button",name="Fullscreen",exact=True).click()
                            expect(screen.locator("#artifact-presentation")).to_have_class("is-expanded")
                            expect(screen.get_by_role("button",name="Exit fullscreen")).to_be_visible()
                            self.assertGreater(screen.locator("#artifact-frame").bounding_box()["width"],1100)
                            identity.set("producer")
                            r.publish_channel(ch,{"cpu":71,"label":"Updated"},1)
                            r.publish_channel_records(col,{"2":{"title":"Second event","thumbnail_url":"https://cdn.example.test/two.png","permalink":"javascript:alert(1)"}},"batch2")
                            expect(frame.locator("#cpu")).to_have_text("71",timeout=10000)
                            expect(frame.locator("#events li span").first).to_have_text("Second event")
                            self.assertEqual(frame.locator("#events li a").first.get_attribute("href"),None)
                            expect(frame.locator("#events li a").nth(1)).to_have_attribute("href","https://links.example.test/one")
                            expect(frame.locator("#events li img").first).to_have_js_property("naturalWidth",1,timeout=10000)
                            self.assertTrue(frame.locator("body").evaluate("el=>window.__sameDocument"))
                            screen.get_by_role("button",name="Exit fullscreen").click()
                            expect(screen.locator("#artifact-presentation")).not_to_have_class("is-expanded")
                            self.assertTrue(frame.locator("body").evaluate("el=>window.__sameDocument"))
                            identity.set("editor")
                            r.update_artifact(a,source.replace("Home lab</h1>","Shared layout</h1>"),1)
                            expect(frame.locator("h1")).to_have_text("Shared layout",timeout=10000)
                            expect(frame.locator("#cpu")).to_have_text("71")
                            self.assertIsNone(frame.locator("body").evaluate("el=>window.__sameDocument"))
                            identity.set("owner")
                            images.unlink_artifact_image(a,aid)
                            expect(frame.locator("#chart")).not_to_have_attribute("src",__import__("re").compile(r".+"),timeout=10000)
                            b.revoke_artifact_binding(a,"metrics",1)
                            expect(frame.locator("#cpu")).to_have_text("—",timeout=10000)
                            expect(screen.locator("#artifact-status")).to_contain_text("unavailable")
                            screen.evaluate("document.documentElement.dataset.theme='dark'")
                            expect(frame.locator("html")).to_have_attribute("data-theme","dark")
                            screen.set_viewport_size({"width":390,"height":844})
                            expect(screen.locator("#artifact-frame")).to_be_visible()
                            # Exercise the mobile in-page fallback with the native API unavailable.
                            screen.evaluate("document.getElementById('artifact-presentation').requestFullscreen=undefined")
                            screen.get_by_role("button",name="Fullscreen",exact=True).click()
                            expect(screen.locator("#artifact-presentation")).to_have_class("is-expanded")
                            self.assertLessEqual(screen.evaluate("document.documentElement.scrollWidth"),390)
                            screen.keyboard.press("Escape")
                            expect(screen.locator("#artifact-presentation")).not_to_have_class("is-expanded")
                            expect(screen.get_by_role("button",name="Fullscreen",exact=True)).to_be_focused()
                            self.assertEqual(external,[])
                            if os.getenv("ARTIFACT_SCREENSHOT"): screen.screenshot(path=os.environ["ARTIFACT_SCREENSHOT"])
                            screen.get_by_text("Data bindings (2)",exact=True).click()
                            screen.locator("select[name=channel_id]").select_option(ch)
                            screen.get_by_role("button",name="Choose fields").click()
                            expect(screen.get_by_role("heading",name="Bind channel fields")).to_be_visible()
                            screen.locator("input[type=checkbox][value=cpu]").check()
                            screen.locator("input[name=alias]").fill("cpu_only")
                            screen.get_by_role("button",name="Save and approve binding").click()
                            expect(screen.locator("#artifact-frame")).to_be_visible()
                            self.assertEqual(web.state("test",a,-1)[0]["bindings"]["cpu_only"]["data"],{"cpu":71})
                            self.assertLessEqual(screen.evaluate("document.documentElement.scrollWidth"),390)
                            # Actual dashboard markup and its responsive native form controls.
                            screen.set_viewport_size({"width":1200,"height":820})
                            screen.goto(f"http://127.0.0.1:{port}/dashboard/data-hub")
                            expect(screen.locator("#data-hub")).to_be_visible()
                            screen.get_by_text("New hub",exact=True).click()
                            hub_form=screen.locator("#data-hub .resource-create").first
                            expect(hub_form.get_by_label("Hub name")).to_be_visible()
                            expect(hub_form.locator("select[name=owner]")).to_have_value("@user")
                            hub_form.locator("select[name=owner]").select_option("owner")
                            expect(hub_form.locator("select[name=owner]")).to_have_value("owner")
                            hub_form.locator("select[name=owner]").select_option("@user")
                            hub_form.get_by_text("Initial agent access",exact=True).click()
                            hub_form.get_by_label("Permission for Owner assistant").select_option("assigner")
                            hub_form.get_by_label("Permission for Editor assistant").select_option("viewer")
                            expect(hub_form.get_by_label("Permission for Owner assistant")).to_have_value("assigner")
                            expect(hub_form.get_by_label("Permission for Editor assistant")).to_have_value("viewer")

                            screen.get_by_text("New channel",exact=True).click()
                            channel_form=screen.locator("#data-hub .resource-create").nth(1)
                            channel_form.locator("select[name=mode]").select_option("collection")
                            expect(channel_form.locator("select[name=mode]")).to_have_value("collection")
                            channel_form.get_by_text("Optional data schema",exact=True).click()
                            expect(channel_form.get_by_label("JSON Schema (optional)")).to_be_visible()
                            channel_form.get_by_label("JSON Schema (optional)").fill('{"type":"object"}')
                            screen.set_viewport_size({"width":390,"height":844})
                            screen.evaluate("document.documentElement.dataset.theme='dark'")
                            expect(channel_form.locator("select[name=hub_id]")).to_be_visible()
                            self.assertLessEqual(screen.evaluate("document.documentElement.scrollWidth"),390)
                            screen.locator("nav [data-view=artifacts]").click()
                            expect(screen.locator("#artifacts")).to_be_visible()
                            screen.get_by_text("New artifact",exact=True).click()
                            expect(screen.get_by_label("Artifact name")).to_be_visible()
                            expect(screen.locator("#artifacts").locator("select[name=owner]").first).to_have_value("@user")
                            screen.locator("#artifacts .resource-card").first.get_by_text("Manage access",exact=True).click()
                            expect(screen.locator("#artifacts .resource-card").first.get_by_label("Permission for Editor assistant")).to_be_visible()
                            expect(screen.locator("#artifacts .resource-card").first.get_by_role("button",name="Delete artifact")).to_be_visible()
                            dismissed=[]
                            def cancel_delete(dialog):
                                dismissed.append(dialog.message)
                                dialog.dismiss()
                            screen.once("dialog",cancel_delete)
                            screen.locator("#artifacts .resource-card").first.get_by_role("button",name="Delete artifact").click()
                            expect(screen.locator("#artifacts")).to_be_visible()
                            self.assertEqual(len(dismissed),1)
                            self.assertIn("Permanently delete this artifact",dismissed[0])
                            screen.locator("#artifacts .resource-card").first.get_by_role("link",name="Activity history").click()
                            expect(screen.locator("body")).to_have_class("workspace")
                            expect(screen.locator("nav [data-view=artifacts]")).to_have_attribute("aria-current","true")
                            expect(screen.locator(".activity-list")).to_be_visible()
                            self.assertLessEqual(screen.evaluate("document.documentElement.scrollWidth"),390)
                            screen.goto(f"http://127.0.0.1:{port}/dashboard/artifact/{a}")
                            expect(screen.locator("#artifact-status")).to_contain_text("Live")
                            screen.get_by_role("button",name="Fullscreen",exact=True).click()
                            r.admin_delete("test",a)
                            expect(screen.locator("#artifact-status")).to_contain_text("Artifact unavailable",timeout=10000)
                            expect(screen.locator("#artifact-frame")).to_have_attribute("srcdoc","")


                        finally: browser.close()
                finally:
                    server.should_exit=True
                    thread.join(timeout=5)
            finally:
                sock.close()
                identity.reset(who)
                workspace.reset(scope)


    def test_editor_item_specific_decisions_after_agent_revocation(self):
        """Exercise actual renderer/confirmation with independent item hosts."""
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp,"items.db")}):
            initialize_database(lambda c:None)
            for name in ("owner","editor"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",("test",name))
            scope=workspace.set("test"); who=identity.set("owner")
            sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            try:
                art=r.create_artifact("Independent decisions")["id"]
                inp=r.create_channel("Items","collection")["id"]
                out=r.create_channel("Answers","collection",schema=actions.RESPONSE_SCHEMA)["id"]
                one={"question_id":"item-1","question":"Review one?","options":["Approve","Reject"]}
                two={"question_id":"item-2","question":"Review two?","options":["Approve","Reject"]}
                three={"question_id":"item-3","question":"Review three?","options":["Approve","Reject"]}
                r.publish_channel_records(inp,{"item-1":one},"one")
                for rid in (art,inp,out):r.grant_access(rid,"editor","editor")
                identity.set("editor")
                binding=actions.bind_artifact_action(art,"items",inp,output_channel_id=out)
                def host(item):
                    return f'<section id="{item}" data-tayori-action="items" data-tayori-question-id="{item}"></section>'
                r.update_artifact(art,host("item-1"),0)
                app=FastAPI();web.install(app,lambda request:{"id":"test"},lambda request:None,page)
                server=uvicorn.Server(uvicorn.Config(app,log_level="critical",lifespan="off"))
                thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True);thread.start()
                try:
                    for _ in range(100):
                        if server.started:break
                        time.sleep(.05)
                    self.assertTrue(server.started)
                    with sync_playwright() as pw:
                        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE","/usr/bin/chromium"),args=["--no-sandbox"])
                        try:
                            screen=browser.new_page(viewport={"width":390,"height":844})
                            screen.goto(f"http://127.0.0.1:{port}/dashboard/artifact/{art}")
                            frame=screen.frame_locator("#artifact-frame")
                            first=frame.locator("#item-1")
                            expect(first.get_by_text("Review one?")).to_be_visible(timeout=10000)
                            screen.once("dialog",lambda d:d.accept())
                            first.get_by_role("button",name="Approve").click()
                            expect(first.get_by_text("Recorded: Approve")).to_be_visible(timeout=10000)
                            identity.set("owner")
                            revoked=actions.revoke_artifact_action(art,"items",binding["revision"])
                            expect(first.get_by_text("Action unavailable",exact=False)).to_be_visible(timeout=10000)
                            identity.set("editor")
                            # Explicit expected-revision re-proposal without owner participation.
                            fresh=actions.bind_artifact_action(art,"items",inp,output_channel_id=out,expected_revision=revoked["revision"])
                            self.assertEqual(fresh["status"],"approved")
                            r.publish_channel_records(inp,{"item-2":two},"two")
                            r.update_artifact(art,host("item-1")+host("item-2")+host("missing"),1)
                            second=frame.locator("#item-2")
                            expect(first.get_by_text("Recorded: Approve")).to_be_visible(timeout=10000)
                            expect(first.get_by_role("button",name="Approve")).to_be_disabled()
                            expect(second.get_by_text("Review two?")).to_be_visible(timeout=10000)
                            expect(second.get_by_role("button")).to_have_count(2)
                            expect(second.get_by_text("Review one?")).to_have_count(0)
                            expect(frame.locator("#missing")).to_have_text("Question unavailable")
                            expect(frame.locator("#missing button")).to_have_count(0)
                            screen.once("dialog",lambda d:d.accept())
                            second.get_by_role("button",name="Reject").click()
                            expect(second.get_by_text("Recorded: Reject")).to_be_visible(timeout=10000)
                            # Retried setup with the same producer/key leaves question revision
                            # and the recorded response untouched; no new choice is offered.
                            replay=r.publish_channel_records(inp,{"item-2":two},"two")
                            self.assertTrue(replay["replayed"])
                            expect(second.get_by_text("Recorded: Reject")).to_be_visible()
                            expect(second.get_by_role("button",name="Approve")).to_be_disabled()
                            r.publish_channel_records(inp,{"item-3":three},"three")
                            r.update_artifact(art,host("item-1")+host("item-2")+host("item-3"),2)
                            third=frame.locator("#item-3")
                            expect(third.get_by_text("Review three?")).to_be_visible(timeout=10000)
                            expect(third.get_by_role("button",name="Approve")).to_be_enabled()
                            expect(first.get_by_text("Recorded: Approve")).to_be_visible()
                            expect(second.get_by_text("Recorded: Reject")).to_be_visible()
                            self.assertEqual([(v["value"]["question_id"],v["value"]["answer"]) for v in r.list_channel_records(out)["records"]],[("item-1","Approve"),("item-2","Reject")])
                            self.assertLessEqual(screen.evaluate("document.documentElement.scrollWidth"),390)
                            if os.getenv("ITEM_ACTION_SCREENSHOT"):screen.screenshot(path=os.environ["ITEM_ACTION_SCREENSHOT"])
                        finally:browser.close()
                finally:server.should_exit=True;thread.join(timeout=5)
            finally:
                sock.close();identity.reset(who);workspace.reset(scope)

if __name__=="__main__":
    unittest.main()
