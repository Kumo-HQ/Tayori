"""Native recipe widget end-to-end, including authorized Data Hub values.

Use TAYORI_RECIPE_FIXTURE and TAYORI_CATALOG_DIR to exercise a local recipe
and real catalog artwork without publishing private dashboard material.
"""
import base64
import copy
import json
import mimetypes
import os
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from urllib.parse import urlsplit
from unittest.mock import patch
from fastapi import FastAPI
import uvicorn
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as r
from tayori.artifacts import web, bindings
from tayori.artifacts import renderer
from tayori.web.views import page
from test_recipe_widget import demo

try:
    from playwright.sync_api import sync_playwright, expect
except ImportError:
    sync_playwright=None

PNG=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jf0sAAAAASUVORK5CYII=")

@unittest.skipUnless(sync_playwright and os.path.isfile(os.getenv("CHROMIUM_EXECUTABLE","/usr/bin/chromium")),"Playwright/Chromium unavailable")
class NativeRecipeBrowser(unittest.TestCase):
    def test_widget_modes_hover_pin_catalog_and_revocation(self):
        self.assertTrue(renderer.recipe_bundle(),"Build the frontend recipe bundle before this test")
        recipe=json.loads(Path(os.environ["TAYORI_RECIPE_FIXTURE"]).read_text()) if os.getenv("TAYORI_RECIPE_FIXTURE") else demo()
        catalog=Path(os.environ["TAYORI_CATALOG_DIR"]) if os.getenv("TAYORI_CATALOG_DIR") else None
        items={kind:[{"id":i,"name":i,"images":{"cute-cel":f"{kind}/{i}/images/cute-cel.webp"}} for i in sorted(ids)] for kind,ids in {
            "ingredients":{i.get("catalogId",i["id"]) for i in recipe["ingredients"]},
            "techniques":{t for a in recipe["actions"] for t in a.get("techniques",[])}}.items()}
        with tempfile.TemporaryDirectory() as temp,patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp,"recipe.db")}):
            initialize_database(lambda c:None)
            run("INSERT INTO participants(owner,name) VALUES (?,?)",("test","owner"))
            ws=workspace.set("test");who=identity.set("owner")
            sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
            a=r.create_artifact("Recipe")["id"]
            ch=r.create_channel("Recipe data",schema={"type":"object","properties":{"recipe":{"type":"object","x-tayori-widget":"recipe-visualizer"}},"required":["recipe"]})["id"]
            r.publish_channel(ch,{"recipe":recipe},0)
            bindings.bind_artifact_channel(a,"daily",ch,{"recipe":"recipe"})
            r.update_artifact(a,'<div id="rv" data-tayori-recipe-field="daily.recipe"></div><script>parent.__unsafe=true</script><img src="https://blocked.invalid/a" onerror="parent.__unsafe=true">',0)
            app=FastAPI();web.install(app,lambda request:{"id":"test"},lambda request:None,page)
            server=uvicorn.Server(uvicorn.Config(app,log_level="critical",lifespan="off"))
            thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True);thread.start()
            try:
                for _ in range(100):
                    if server.started:break
                    time.sleep(.05)
                self.assertTrue(server.started)
                with sync_playwright() as p:
                    browser=p.chromium.launch(executable_path=os.getenv("CHROMIUM_EXECUTABLE","/usr/bin/chromium"),args=["--no-sandbox","--disable-dev-shm-usage"])
                    try:
                        screen=browser.new_page(viewport={"width":1300,"height":900})
                        errors=[];blocked=[];requests=[]
                        screen.on("pageerror",lambda e:errors.append(str(e)))
                        screen.on("request",lambda e:blocked.append(e.url) if "blocked.invalid" in e.url else None)
                        def route(req):
                            u=req.request.url;requests.append(u)
                            path=urlsplit(u).path
                            # Approved fixed public repository source, mocked transport
                            # (real cached assets for the private local regression).
                            marker="cooking-catalog@main/" if "cdn.jsdelivr.net/" in u else "cooking-catalog/main/"
                            relative=path.split(marker,1)[-1]
                            if catalog and (catalog/relative).is_file():
                                req.fulfill(path=str(catalog/relative),content_type=mimetypes.guess_type(relative)[0] or "application/octet-stream",headers={"Access-Control-Allow-Origin":"*"})
                            elif relative=="index.json":
                                req.fulfill(json=items,headers={"Access-Control-Allow-Origin":"*"})
                            elif relative.endswith("metadata.json"):
                                kind,slug,_=relative.split("/")
                                data=next((x for x in items[kind] if x["id"]==slug),None)
                                req.fulfill(json=data,headers={"Access-Control-Allow-Origin":"*"})
                            elif relative.endswith(".webp"):
                                req.fulfill(body=PNG,content_type="image/png",headers={"Access-Control-Allow-Origin":"*"})
                            else:req.abort()
                        screen.route("https://cdn.jsdelivr.net/gh/Kumo-HQ/cooking-catalog@main/**",route)
                        screen.route("https://raw.githubusercontent.com/Kumo-HQ/cooking-catalog/main/**",route)
                        screen.goto(f"http://127.0.0.1:{port}/dashboard/artifact/{a}")
                        frame=screen.frame_locator("#artifact-frame");widget=frame.locator("#rv")
                        table=widget.get_by_role("button",name="Table",exact=True)
                        expect(table).to_be_visible(timeout=15000)
                        expect(table).to_have_attribute("aria-pressed","true")
                        first=widget.locator('[data-recipe-kind="ingredient"]').first
                        expect(first).to_be_visible()
                        if catalog:
                            expect(first.locator("img").first).to_be_visible(timeout=8000)
                            self.assertGreater(first.locator("img").first.evaluate("el=>el.naturalWidth"),0)
                        else:
                            expect(first.locator("img").first).to_have_js_property("naturalWidth",1,timeout=8000)
                        self.assertEqual(widget.locator('[data-recipe-kind="ingredient"]').count(),len(recipe["ingredients"]))
                        if catalog:
                            expect(widget.locator('[data-recipe-kind="ingredient"] img')).to_have_count(len(recipe["ingredients"]))
                            self.assertTrue(widget.locator('[data-recipe-kind="ingredient"] img').evaluate_all("imgs=>imgs.every(i=>i.complete && i.naturalWidth>0)"))
                        # Hover highlights connections, click opens the original library's details.
                        first.hover();self.assertTrue(first.evaluate("el=>el.style.boxShadow.length>0"))
                        first.click();expect(widget.get_by_role("region",name="Recipe details")).to_be_visible()
                        expect(first).to_have_attribute("aria-pressed","true")
                        widget.get_by_role("button",name="Close",exact=True).click()
                        for mode in ("Graph","Gantt","Table"):
                            button=widget.get_by_role("button",name=mode,exact=True);button.click()
                            expect(button).to_have_attribute("aria-pressed","true")
                            expect(widget.locator('[data-recipe-kind="action"]').first).to_be_visible()
                            node=widget.locator('[data-recipe-kind="action"]').first
                            node.click();expect(widget.get_by_role("region",name="Recipe details")).to_be_visible()
                            widget.get_by_role("button",name="Close",exact=True).click()
                        self.assertTrue(requests)
                        if catalog:
                            # Check every unique ingredient and technique WebP request.
                            for kind,entries in items.items():
                                for entry in entries:
                                    self.assertTrue(any(entry["images"]["cute-cel"] in URL for URL in requests),entry["id"])
                            art=widget.locator('[data-recipe-kind="action"] img')
                            self.assertGreaterEqual(art.count(),len(recipe["actions"]))
                            self.assertTrue(art.evaluate_all("imgs=>imgs.every(i=>i.complete && i.naturalWidth>0)"))
                        self.assertEqual(blocked,[])
                        self.assertIsNone(screen.evaluate("window.__unsafe"))
                        self.assertEqual(frame.locator("body").evaluate("el=>window.origin"),"null")
                        if os.getenv("TAYORI_RECIPE_SCREENSHOT"):
                            widget.screenshot(path=os.environ["TAYORI_RECIPE_SCREENSHOT"])
                        # The original package rejects missing ingredient links and
                        # blocks arbitrary image sources even inside an approved field.
                        invalid=copy.deepcopy(recipe)
                        invalid["ingredients"].append({"id":"unlinked-test","label":"Unlinked"})
                        r.publish_channel(ch,{"recipe":invalid},1)
                        expect(widget.get_by_role("status")).to_contain_text("Recipe unavailable",timeout=12000)
                        external=copy.deepcopy(recipe)
                        external["ingredients"][0]["image"]={"source":"url","value":"https://blocked.invalid/pixel"}
                        r.publish_channel(ch,{"recipe":external},2)
                        expect(widget.get_by_role("status")).to_contain_text("Only Cooking Catalog",timeout=12000)
                        self.assertEqual(blocked,[])
                        r.publish_channel(ch,{"recipe":recipe},3)
                        expect(widget.get_by_role("button",name="Table",exact=True)).to_be_visible(timeout=15000)
                        # Revoked projection disappears, and an injected source cannot replace it.
                        bindings.revoke_artifact_binding(a,"daily",1)
                        expect(widget.get_by_role("status")).to_contain_text("Recipe unavailable",timeout=12000)
                        self.assertEqual(errors,[])
                    finally:browser.close()
            finally:
                server.should_exit=True;thread.join(timeout=5);sock.close();identity.reset(who);workspace.reset(ws)
