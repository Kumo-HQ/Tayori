"""Authenticated browser viewer: conditional polling, isolated template, projected data."""
import hashlib
import html
import json
from urllib.parse import parse_qs
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from ..resources import service as r
from . import bindings, renderer, images

HEADERS={"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY"}

VIEWER_JS = r"""
(() => {
 const frame=document.getElementById('artifact-frame'), status=document.getElementById('artifact-status');
 const revision=document.getElementById('artifact-revision');
 const url=frame.dataset.stateUrl;
 let version=-1, etag='', latest={}, assets=Object.create(null), loaded=false, stopped=false, timer, active=false, liveLabel='Live';
 const send=()=>{if(loaded && frame.contentWindow) frame.contentWindow.postMessage({
   type:'tayori:artifact-data',bindings:latest,images:assets,theme:document.documentElement.dataset.theme
 },'*')};
 frame.addEventListener('load',()=>{loaded=true;send()});
 new MutationObserver(send).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 const schedule=(ms=3000)=>{clearTimeout(timer);if(!stopped)timer=setTimeout(refresh,ms)};
 async function refresh(){
   if(stopped || active)return;
   active=true;
   if(document.hidden){active=false;schedule();return;}
   try{
     const res=await fetch(url+'?known_version='+version,{credentials:'same-origin',cache:'no-store',headers:etag?{'If-None-Match':etag}:{},signal:AbortSignal.timeout(10000)});
     if(res.status===401 || res.status===404){frame.srcdoc='';latest={};assets=Object.create(null);stopped=true;status.textContent='Access unavailable. Sign in again to continue.';return;}
     if(res.status===304){status.textContent=liveLabel;return;}
     if(!res.ok)throw Error('Refresh failed');
     const state=await res.json();
     latest=state.bindings;
     const incoming=Object.create(null);
     for(const image of state.images || []){
       if(!/^[0-9a-f-]{36}$/.test(image.id))continue;
       if(Object.prototype.hasOwnProperty.call(assets,image.id)) incoming[image.id]=assets[image.id];
       else {
         const res=await fetch(url.replace(/\/state$/,'/image/')+image.id,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(10000)});
         if(res.ok) incoming[image.id]=await res.blob();
         else throw Error('Image unavailable');
       }
     }
     assets=incoming;
     if(state.version!==version){
       if(typeof state.document!=='string')throw Error('Missing layout');
       version=state.version;loaded=false;frame.srcdoc=state.document;revision.textContent='Revision '+version;
     } else send();
     etag=res.headers.get('ETag')||'';
     const unavailable=Object.values(latest).some(b=>b.status==='unavailable');
     liveLabel=unavailable?'Live · Some bindings unavailable':'Live';status.textContent=liveLabel;
   }catch{
     latest={};assets=Object.create(null);send();etag='';status.textContent='Connection interrupted · Retrying';
   }finally{active=false;schedule();}
 }
 document.addEventListener('visibilitychange',()=>{if(!document.hidden){clearTimeout(timer);refresh()}});
 window.addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);latest={};assets=Object.create(null);frame.srcdoc=''});
 window.addEventListener('pageshow',()=>{if(stopped){stopped=false;version=-1;etag='';refresh()}});
 refresh();
})();
"""

def state(scope, artifact_id, known_version):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact": raise ValueError("Artifact not available")
        payload={"version":a["version"],"bindings":bindings.data(c,a),"images":images.metadata(c,artifact_id)}
        etag='"'+hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()+'"'
        if a["version"]!=known_version:
            rev=r.read_version(c,a,"owner",None)["revision"]
            payload["document"]=renderer.document(rev["value"] if rev else "")
        return payload,etag

def viewer_markup(a, items):
    e=lambda x:html.escape(str(x),quote=True)
    rid=e(a["id"])
    controls=[]
    for b in items:
        details=", ".join(f"{key} ← {path}" for key,path in b["fields"].items())
        action_buttons=""
        if b["status"]=="pending":
            action_buttons+="<button name='action' value='approve'>Approve binding</button>"
        if b["status"]=="revoked" and b["admin_managed"]:
            action_buttons+="<button class='secondary' name='action' value='unlock'>Allow new proposal</button>"
        if b["status"]!="revoked":
            action_buttons+="<button class='danger-outline' name='action' value='revoke'>Revoke</button>"
        controls.append(f"""<div class='agent artifact-binding'><div><strong>{e(b['alias'])}</strong><small>{e(b['channel_title'])} · {e(b['status'])} · {e(details)}</small></div>
        <form method='post' action='/dashboard/artifact-binding'><input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='alias' value='{e(b['alias'])}'><input type='hidden' name='revision' value='{b['revision']}'>{action_buttons}</form></div>""")
    return f"""<section class='view' id='artifacts'><div class='artifact-toolbar'><div><a href='/dashboard/artifacts'>← Artifacts</a><h1>{e(a['title'])}</h1></div>
    <div class='artifact-indicators'><small id='artifact-revision'>Loading revision</small><span class='credential-state'><i class='valid'></i><span id='artifact-status' role='status'>Connecting…</span></span></div></div>
    <div class='artifact-surface'><iframe id='artifact-frame' title='Dashboard: {e(a['title'])}' sandbox='allow-scripts' referrerpolicy='no-referrer' data-state-url='/dashboard/artifact/{rid}/state'></iframe></div>
    <details class='panel artifact-bindings'><summary>Data bindings ({len(items)})</summary><p class='muted'>Approved fields are shared with all artifact viewers. Revoke a binding to stop sharing.</p>{''.join(controls) or '<p>No data bindings yet.</p>'}</details></section><script>{VIEWER_JS}</script>"""

def install(app,current,origin,page):
    @app.get("/dashboard/artifact/{artifact_id}",response_class=HTMLResponse)
    def view(request:Request,artifact_id:str):
        user=current(request)
        if not user: return RedirectResponse("/login",303)
        try:
            with r.transaction() as c:
                a=r.resource(c,user["id"],artifact_id)
                if a["kind"]!="artifact": raise ValueError("Artifact not available")
            items=bindings.admin_bindings(user["id"],artifact_id)
        except ValueError as exc: raise HTTPException(404,"Artifact not available") from exc
        return page(viewer_markup(a,items),dashboard=True,headers=HEADERS)

    @app.get("/dashboard/artifact/{artifact_id}/state")
    def get_state(request:Request,artifact_id:str,known_version:int=-1):
        user=current(request)
        if not user: raise HTTPException(401)
        try: payload,etag=state(user["id"],artifact_id,known_version)
        except ValueError as exc: raise HTTPException(404,"Artifact not available") from exc
        headers=HEADERS|{"ETag":etag}
        if known_version==payload["version"] and request.headers.get("if-none-match")==etag:
            return Response(status_code=304,headers=headers)
        return JSONResponse(payload,headers=headers)

    @app.get("/dashboard/artifact/{artifact_id}/image/{attachment_id}")
    def get_image(request:Request,artifact_id:str,attachment_id:str):
        user=current(request)
        if not user: raise HTTPException(401)
        with r.transaction() as c:
            row=c.execute("""SELECT a.data,a.mime_type FROM artifact_images i
                JOIN shared_resources s ON s.id=i.artifact_id
                JOIN attachments a ON a.id=i.attachment_id AND a.workspace=s.workspace
                WHERE i.artifact_id=? AND i.attachment_id=? AND s.workspace=? AND s.kind='artifact'""",
                (artifact_id,attachment_id,user["id"])).fetchone()
            from ..core.config import INLINE_IMAGE_TYPES
            if not row or row["mime_type"] not in INLINE_IMAGE_TYPES: raise HTTPException(404)
            return Response(row["data"],media_type=row["mime_type"],headers=HEADERS|{"Content-Security-Policy":"default-src 'none'; sandbox"})

    @app.post("/dashboard/artifact-binding")
    async def manage_binding(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        form=parse_qs((await request.body()).decode())
        rid=form.get("artifact_id",[""])[0]
        try:
            bindings.admin_change(user["id"],rid,form.get("alias",[""])[0],int(form.get("revision",[""])[0]),form.get("action",[""])[0])
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc
        return RedirectResponse("/dashboard/artifact/"+rid,303)
