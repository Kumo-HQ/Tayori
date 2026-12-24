"""Authenticated browser viewer: conditional polling, isolated template, projected data."""
import hashlib
import html
import json
import os
from urllib.parse import parse_qs
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from ..resources import service as r
from . import bindings, renderer, images, actions, thumbnails, scripts, script_document

HEADERS={"Cache-Control":"no-store","Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff","X-Frame-Options":"DENY"}
# Native same-origin form POSTs from a no-referrer page serialize Origin as
# null in Chromium. Preserve the browser's actual origin for the trusted
# authenticated admin HTML, while still sending no cross-site referrer.
PAGE_HEADERS=HEADERS|{"Referrer-Policy":"same-origin"}

VIEWER_JS = r"""
(() => {
 const frame=document.getElementById('artifact-frame'), status=document.getElementById('artifact-status');
 const revision=document.getElementById('artifact-revision');
 const url=frame.dataset.stateUrl;
 const presentation=document.getElementById('artifact-presentation');
 const fullscreen=document.getElementById('artifact-fullscreen');
 const fullscreenLabel=document.getElementById('artifact-fullscreen-label');
 let nativeFullscreen=false, entering=false;
 function expanded(on){
   presentation.classList.toggle('is-expanded',on);
   document.body.classList.toggle('artifact-expanded',on);
   for(const element of document.querySelectorAll('.sidebar,#artifacts > :not(#artifact-presentation):not(script)')) element.inert=on;
   fullscreen.setAttribute('aria-pressed',String(on));
   fullscreenLabel.textContent=on?'Exit fullscreen':'Fullscreen';
   fullscreen.querySelector('path').setAttribute('d',on?'M3 8h3a2 2 0 0 0 2-2V3m13 5h-3a2 2 0 0 1-2-2V3M8 21v-3a2 2 0 0 0-2-2H3m13 5v-3a2 2 0 0 1 2-2h3':'M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3');
 }
 async function toggleFullscreen(){
   if(entering)return;
   if(presentation.classList.contains('is-expanded')){
     if(document.fullscreenElement===presentation){
       try{await document.exitFullscreen()}catch{}
     }
     nativeFullscreen=false;expanded(false);fullscreen.focus();return;
   }
   entering=true;expanded(true);
   try {
     if(presentation.requestFullscreen){
       await presentation.requestFullscreen();
       nativeFullscreen=document.fullscreenElement===presentation;
     }
   }catch{/* In-page fullscreen works on browsers that disallow the native API. */}
   finally{entering=false;fullscreen.focus();}
 }
 fullscreen.addEventListener('click',toggleFullscreen);
 document.addEventListener('fullscreenchange',()=>{
   if(document.fullscreenElement===presentation){nativeFullscreen=true;expanded(true);}
   else if(nativeFullscreen){nativeFullscreen=false;expanded(false);fullscreen.focus();}
 });
 document.addEventListener('keydown',event=>{
   if(event.key==='Escape' && presentation.classList.contains('is-expanded') && !document.fullscreenElement){
     event.preventDefault();expanded(false);fullscreen.focus();
   }
 });
 let thumbnailRefs={}, thumbnailAssets=new Map(), thumbnailPending=new Set();
 let scriptWidgets=Object.create(null),scriptAssets=new Map();
 function clearScripts(){scriptAssets.clear();scriptWidgets=Object.create(null);}
 async function loadScripts(incoming){
   const next=Object.create(null), keep=new Set();
   await Promise.all(Object.entries(incoming||{}).slice(0,8).map(async ([alias,spec])=>{
     if(!/^[A-Za-z][A-Za-z0-9_-]{0,47}$/.test(alias)||!Number.isInteger(spec?.revision)||spec.revision<1)return;
     const key=alias+':'+spec.revision;
     keep.add(key);
     try{
       let blob=scriptAssets.get(key);
       if(!blob){
         const response=await fetch(url.replace(/\/state$/,'/script-widget/')+alias+'/'+spec.revision,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(10000)});
         if(!response.ok)return;
         const bytes=await response.arrayBuffer();
         if(bytes.byteLength>262144)return;
         blob=new Blob([bytes],{type:'text/html'});
         scriptAssets.set(key,blob);
       }
       next[alias]={revision:spec.revision,access_key:spec.access_key,data:spec.data,blob};
     }catch{/* A revoked or invalid registration remains unavailable. */}
   }));
   for(const key of scriptAssets.keys())if(!keep.has(key))scriptAssets.delete(key);
   scriptWidgets=next;
 }
 let version=-1, scriptPolicy='', etag='', latest={}, choices={}, submitting=false, assets=Object.create(null), loaded=false, stopped=false, timer, active=false, liveLabel='Live';
 const send=()=>{if(loaded && frame.contentWindow) frame.contentWindow.postMessage({
   type:'tayori:artifact-data',bindings:latest,actions:choices,artifactRevision:version,images:assets,thumbnails:thumbnailRefs,scriptWidgets,theme:document.documentElement.dataset.theme
 },'*')};
 frame.addEventListener('load',()=>{loaded=true;send()});
 new MutationObserver(send).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
 window.addEventListener('message',async event=>{
   if(event.source!==frame.contentWindow || event.origin!=='null' || !event.data || stopped || !loaded)return;
   if(event.data.type==='tayori:thumbnail-request'){
     const key=event.data.key;
     if(typeof key!=='string' || !/^[a-f0-9]{64}$/.test(key) || !Object.values(thumbnailRefs).includes(key))return;
     const target=frame.contentWindow;
     const deliver=blob=>{if(!stopped && loaded && Object.values(thumbnailRefs).includes(key))
       target.postMessage({type:'tayori:thumbnail-result',key,blob},'*')};
     if(thumbnailAssets.has(key)){deliver(thumbnailAssets.get(key));return;}
     if(thumbnailPending.has(key))return;
     thumbnailPending.add(key);
     try{
       const response=await fetch(url.replace(/\/state$/,'/thumbnail/')+key,{credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(15000)});
       const blob=response.ok?await response.blob():null;
       if(blob && Object.values(thumbnailRefs).includes(key))thumbnailAssets.set(key,blob);
       deliver(blob);
     }catch{deliver(null)}finally{thumbnailPending.delete(key);}
     return;
   }
   if(event.data.type!=='tayori:artifact-action' || submitting)return;
   const m=event.data;
   const b=Object.prototype.hasOwnProperty.call(choices,m.alias)?choices[m.alias]:null;
   const q=b?.questions?.find(q=>q.question_id===m.question_id && q.question_revision===m.question_revision);
   if(!b || b.status!=='ready' || b.revision!==m.action_revision || m.artifact_revision!==version || !q || q.answered!==null || !q.options.includes(m.answer))return;
   submitting=true;
   try {
     if(!window.confirm('Record your response?\n\n'+q.question+'\n\nAnswer: '+m.answer+'\nDestination: '+b.destination))return;
     const res=await fetch(url.replace(/\/state$/,'/action'),{method:'POST',credentials:'same-origin',cache:'no-store',
       headers:{'Content-Type':'application/json'},body:JSON.stringify({alias:m.alias,action_revision:m.action_revision,
       artifact_revision:m.artifact_revision,question_id:m.question_id,question_revision:m.question_revision,answer:m.answer}),signal:AbortSignal.timeout(10000)});
     if(!res.ok){const error=await res.json().catch(()=>({}));window.alert(typeof error.detail==='string'?error.detail:'Response was not saved. Refresh and try again.');}
     etag='';clearTimeout(timer);refresh();
   }catch{window.alert('Could not confirm the response was saved. Refresh before retrying.');}
   finally{submitting=false;}
 });
 const schedule=(ms=3000)=>{clearTimeout(timer);if(!stopped)timer=setTimeout(refresh,ms)};
 async function refresh(){
   if(stopped || active)return;
   active=true;
   if(document.hidden){active=false;schedule();return;}
   try{
     const res=await fetch(url+'?known_version='+version,{credentials:'same-origin',cache:'no-store',headers:etag?{'If-None-Match':etag}:{},signal:AbortSignal.timeout(10000)});
     if(res.status===401 || res.status===404){frame.srcdoc='';latest={};choices={};assets=Object.create(null);thumbnailRefs={};thumbnailAssets.clear();clearScripts();stopped=true;status.textContent='Artifact unavailable or access revoked.';return;}
     if(res.status===304){status.textContent=liveLabel;return;}
     if(!res.ok)throw Error('Refresh failed');
     const state=await res.json();
     latest=state.bindings;choices=state.actions||{};
     thumbnailRefs=state.thumbnails||{};
     for(const key of thumbnailAssets.keys())if(!Object.values(thumbnailRefs).includes(key))thumbnailAssets.delete(key);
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
     await loadScripts(state.script_widgets);
     if(state.version!==version || state.script_policy!==scriptPolicy){
       if(typeof state.document!=='string')throw Error('Missing layout');
       version=state.version;scriptPolicy=state.script_policy;loaded=false;frame.srcdoc=state.document;revision.textContent='Revision '+version;
     } else send();
     etag=res.headers.get('ETag')||'';
     const unavailable=Object.values(latest).some(b=>b.status==='unavailable');
     liveLabel=unavailable?'Live · Some bindings unavailable':'Live';status.textContent=liveLabel;
   }catch{
     latest={};choices={};assets=Object.create(null);thumbnailRefs={};thumbnailAssets.clear();clearScripts();send();etag='';status.textContent='Connection interrupted · Retrying';
   }finally{active=false;schedule();}
 }
 document.addEventListener('visibilitychange',()=>{if(!document.hidden){clearTimeout(timer);refresh()}});
 window.addEventListener('pagehide',()=>{stopped=true;clearTimeout(timer);latest={};choices={};assets=Object.create(null);thumbnailRefs={};thumbnailAssets.clear();clearScripts();frame.srcdoc=''});
 window.addEventListener('pageshow',()=>{if(stopped){stopped=false;version=-1;scriptPolicy='';etag='';refresh()}});
 refresh();
})();
"""

def state(scope, artifact_id, known_version, forbidden_origins=()):
    with r.transaction() as c:
        a=r.resource(c,scope,artifact_id)
        if a["kind"]!="artifact": raise ValueError("Artifact not available")
        payload={"version":a["version"],"bindings":bindings.data(c,a),"actions":actions.data(c,a),"images":images.metadata(c,artifact_id)}
        rev=r.read_version(c,a,"owner",None)["revision"]
        source=rev["value"] if rev else ""
        payload["thumbnails"]=thumbnails.manifest(source,payload["bindings"])
        parser=renderer.Template()
        parser.feed(source);parser.close()
        payload["script_widgets"]={}
        script_urls=set()
        asset_origins=set()
        for alias,record in scripts.active(c,a).items():
            if alias in parser.script_aliases:
                try:script_document.assert_external(record,forbidden_origins)
                except ValueError:continue
                data=scripts.project_data(record,payload["bindings"])
                access_key=hashlib.sha256(json.dumps(record["active_data_fields"],sort_keys=True).encode()).hexdigest()
                payload["script_widgets"][alias]={"revision":record["revision"],"access_key":access_key,"data":data}
                script_urls.update(x["url"] for x in record["libraries"])
                asset_origins.update(record["asset_origins"])
        policy=[sorted(script_urls),sorted(asset_origins),sorted(payload["script_widgets"])]
        payload["script_policy"]=hashlib.sha256(json.dumps(policy).encode()).hexdigest()
        etag='"'+hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()+'"'
        # If owner registration policy changes the outer sandbox document
        # must refresh even when the artifact's authored revision is unchanged.
        if a["version"]!=known_version or parser.script_aliases:
            payload["document"]=renderer.document(source,policy[0],policy[1])
        return payload,etag

def viewer_markup(a, items, sources=(), action_items=(), action_sources=(), action_hubs=(), script_items=(), script_proposals=()):
    e=lambda x:html.escape(str(x),quote=True)
    rid=e(a["id"])
    controls=[]
    for b in items:
        details=", ".join(f"{key} ← {path}" + (" ("+"/".join(b["output_types"][key])+")" if key in b.get("output_types",{}) else "") for key,path in b["fields"].items())
        action_buttons=""
        if b["status"]=="pending":
            action_buttons+="<button name='action' value='approve'>Approve binding</button>"
        if b["status"]=="revoked" and b["admin_managed"]:
            action_buttons+="<button class='secondary' name='action' value='unlock'>Allow new proposal</button>"
        if b["status"]!="revoked":
            action_buttons+="<button class='danger-outline' name='action' value='revoke'>Revoke</button>"
        controls.append(f"""<div class='agent artifact-binding'><div><strong>{e(b['alias'])}</strong><small>{e(b['channel_title'])} · {e(b['status'])} · {e(details)}</small></div>
        <form method='post' action='/dashboard/artifact-binding'><input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='alias' value='{e(b['alias'])}'><input type='hidden' name='revision' value='{b['revision']}'>{action_buttons}</form></div>""")
    options="".join(f"<option value='{e(ch['id'])}'>{e(ch['title'])}</option>" for ch in sources)
    picker=f"""<form class='schema-picker' method='get' action='/dashboard/artifact/{rid}/bind'>
      <label>Schema channel<select name='channel_id' required>{options}</select></label>
      <div class='profile-actions'><button type='submit' class='secondary'>Choose fields</button></div></form>""" if sources else ""
    from ..web.resources import delete_control
    action_panel=action_markup(a,action_items,action_sources,action_hubs)
    script_panel=script_markup(a,script_items,script_proposals)
    return f"""<section class='view' id='artifacts'><div id='artifact-presentation'><div class='artifact-toolbar'><div><a class='artifact-back' href='/dashboard/artifacts'>← Artifacts</a><h1>{e(a['title'])}</h1></div>
    <div class='artifact-indicators'><small id='artifact-revision'>Loading revision</small><span class='credential-state'><i class='valid'></i><span id='artifact-status' role='status'>Connecting…</span></span>
    <button class='secondary' type='button' id='artifact-fullscreen' aria-pressed='false'>
    <svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'><path d='M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m13-5v3a2 2 0 0 1-2 2h-3'/></svg><span id='artifact-fullscreen-label'>Fullscreen</span></button></div></div>
    <div class='artifact-surface'><iframe id='artifact-frame' title='Dashboard: {e(a['title'])}' sandbox='allow-scripts allow-popups allow-popups-to-escape-sandbox' referrerpolicy='no-referrer' data-state-url='/dashboard/artifact/{rid}/state'></iframe></div></div>
    <details class='panel artifact-bindings'><summary>Data bindings ({len(items)})</summary><p class='muted'>Approved fields are shared with all artifact viewers. Revoke a binding to stop sharing.</p>{''.join(controls) or '<p>No data bindings yet.</p>'}{picker}</details>{action_panel}{script_panel}{delete_control(a)}</section><script>{VIEWER_JS}</script>"""

def script_markup(a,items,proposals=()):
    e=lambda x:html.escape(str(x),quote=True)
    rid=e(a["id"])
    rows=[]
    for entry in items:
        alias=e(entry["alias"])
        status=e(entry["status"])
        revision=entry["revision"]
        manifest={k:entry[k] for k in ("alias","libraries","script","data_fields","asset_origins") if k in entry}
        details=e(json.dumps(manifest,ensure_ascii=False,indent=2))
        rows.append(f"""<details class='resource-schema'><summary>{alias} · {status} · revision {revision}</summary>
            <form method='post' action='/dashboard/artifact-script' class='profile-form'>
            <input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='expected_revision' value='{revision}'>
            <textarea name='manifest' rows='10' maxlength='90000' aria-label='Script manifest'>{details}</textarea>
            <div class='profile-actions'><button name='operation' value='set'>Save approved revision</button>
            <button class='danger-outline' name='operation' value='revoke'>Revoke</button></div></form></details>""")
    pending=[]
    for proposal in proposals:
        if proposal["status"]!="pending":continue
        manifest={k:proposal[k] for k in ("alias","libraries","script","data_fields","asset_origins","expected_revision")}
        details=e(json.dumps(manifest,ensure_ascii=False,indent=2))
        pending.append(f"""<details class='resource-schema'><summary>Pending: {e(proposal["alias"])} · {e(proposal["proposer"])}</summary>
          <pre style='white-space:pre-wrap;overflow-wrap:anywhere'>{details}</pre>
          <form method='post' action='/dashboard/artifact-script' class='profile-form'>
            <input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='proposal_id' value='{e(proposal["proposal_id"])}'>
            <div class='profile-actions'><button name='operation' value='approve_proposal'>Approve exact proposal</button>
            <button class='danger-outline' name='operation' value='reject_proposal'>Reject proposal</button></div></form></details>""")
    template=e(json.dumps({"alias":"my_widget","libraries":[],"script":"document.getElementById('app').textContent = 'Hello';","data_fields":{},"asset_origins":[]},indent=2))
    return f"""<details class='panel artifact-bindings'><summary>Script widgets ({len(items)})</summary>
      <p>These scripts execute in a separate opaque browser sandbox. Review the full script, pinned public libraries, selected fields and network origins before approving: an approved script can intentionally send its selected data to approved external hosts. Never approve an origin or script you do not trust.</p>
      {''.join(rows) or '<p>No scripts registered.</p>'}
      {''.join(pending)}
      <details class='resource-schema'><summary>Register script widget</summary><form method='post' action='/dashboard/artifact-script' class='profile-form'>
      <input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='expected_revision' value='0'>
      <textarea name='manifest' rows='10' maxlength='90000' aria-label='Script manifest'>{template}</textarea>
      <div class='profile-actions'><button name='operation' value='set'>Register and approve script</button></div></form></details>
      <small>Render a registered widget with <code>&lt;div data-tayori-script-widget="my_widget"&gt;&lt;/div&gt;</code>.</small></details>"""

def action_markup(a,items,sources,hubs):
    e=lambda x:html.escape(str(x),quote=True)
    rid=e(a["id"])
    rows=[]
    for b in items:
        buttons=""
        if b["status"]=="pending":
            buttons+="<button name='operation' value='approve'>Approve action</button>"
        if b["status"]!="revoked":
            buttons+="<button class='danger-outline' name='operation' value='revoke'>Revoke</button>"
        elif b["admin_managed"]:
            buttons+="<button class='secondary' name='operation' value='unlock'>Allow new proposal</button>"
        rows.append(f"""<div class='agent artifact-binding'><div><strong>{e(b['alias'])}</strong>
            <small>{e(b['input_title'])} → {e(b['output_title'])} · {e(b['status'])}</small></div>
            <form method='post' action='/dashboard/artifact-action'><input type='hidden' name='artifact_id' value='{rid}'>
            <input type='hidden' name='alias' value='{e(b['alias'])}'><input type='hidden' name='revision' value='{b['revision']}'>{buttons}</form></div>""")
    inputs="".join(f"<option value='{e(ch['id'])}'>{e(ch['title'])}</option>" for ch in sources)
    outputs="".join(f"<option value='{e(ch['id'])}'>{e(ch['title'])}</option>" for ch in sources if ch["mode"]=="collection")
    hub_options="".join(f"<option value='{e(h['id'])}'>{e(h['title'])}</option>" for h in hubs)
    create=f"""<details class='resource-schema'><summary>New action binding</summary>
        <form method='post' action='/dashboard/artifact-action' class='profile-form'>
        <input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='operation' value='create'>
        <div class='profile-fields'><label>Action alias<input name='alias' required maxlength='48' placeholder='questions'></label>
        <label>Input channel<select name='input_channel_id' required>{inputs}</select></label>
        <label>Output channel<select name='output_channel_id'><option value=''>Create response collection</option>{outputs}</select></label>
        <label>Output hub (new collection only)<select name='output_hub_id'><option value=''>Create a new hub</option>{hub_options}</select></label></div>
        <small>Use an existing collection OR create a new one. Input and output must be different. Add the action alias to the artifact HTML to render question controls.</small>
        <div class='profile-actions'><button type='submit'>Create and approve action</button></div></form></details>""" if inputs else ""
    return f"""<details class='panel artifact-bindings'><summary>Action bindings ({len(items)})</summary>
        <p class='muted'>The logged-in user can confirm a choice to append a response to an approved output collection. No general write access is granted.</p>
        {''.join(rows) or '<p>No action bindings yet.</p>'}{create}</details>"""


def binding_picker(a,source,items):
    e=lambda x:html.escape(str(x),quote=True)
    rid=e(a["id"])
    rows=[]
    for path,types in source["fields"].items():
        alias=path.replace(".","_")
        if not alias[0].isalpha(): alias="field_"+alias
        if not bindings.valid_name(alias): alias="field_"+alias[:42]
        rows.append(f"""<div class='schema-map-row'><label class='schema-choice'><span><input type='checkbox' name='path' value='{e(path)}'> <code>{e(path)}</code></span><small>{e(' / '.join(types))}</small></label>
          <label>Output name<input name='output:{e(path)}' maxlength='48' value='{e(alias)}' aria-label='Output name for {e(path)}'></label></div>""")
    revisions="".join(f"<input type='hidden' name='revision:{e(b['alias'])}' value='{b['revision']}'>" for b in items)
    existing="<p class='muted'>Existing aliases: "+e(", ".join(b["alias"] for b in items))+". Enter an existing alias only to replace its mapping.</p>" if items else ""
    limit="<label>Record limit (1–20)<input type='number' name='record_limit' min='1' max='20' value='10' required></label>" if source["mode"]=="collection" else ""
    return f"""<section data-resource-activity='artifacts'><a class='resource-back' href='/dashboard/artifact/{rid}'>← {e(a['title'])}</a>
       <h1>Bind channel fields</h1><div class='panel'><h2>{e(source['title'])}</h2><p class='muted'>Schema revision {source['schema_version']} · Select up to 8 fields to share with all current and future artifact viewers.</p>
       <form class='profile-form schema-picker' method='post' action='/dashboard/artifact-schema-binding'>
       <input type='hidden' name='artifact_id' value='{rid}'><input type='hidden' name='channel_id' value='{e(source['id'])}'><input type='hidden' name='schema_version' value='{source['schema_version']}'>{revisions}
       <div class='profile-fields'><label>Binding alias<input name='alias' required maxlength='48' placeholder='metrics'></label>{limit}</div>{existing}
       <div class='schema-field-list'>{''.join(rows)}</div>
       <p class='muted'>Use the alias and output name in the artifact's data-tayori-text attributes. For a collection, use data-tayori-repeat with alias.items.</p>
       <div class='profile-actions'><button type='submit'>Save and approve binding</button></div></form></div></section>"""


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
            sources=bindings.admin_schema_sources(user["id"],artifact_id)
            action_items=actions.admin_list(user["id"],artifact_id)
            with r.transaction() as c:
                action_sources=[dict(ch) for ch in c.execute("SELECT * FROM shared_resources WHERE workspace=? AND kind='channel' ORDER BY title,id",(user["id"],)) if r.LEVEL[r.effective(c,ch,a["owner"])]>=1]
                action_hubs=[dict(h) for h in c.execute("SELECT * FROM shared_resources WHERE workspace=? AND kind='hub' ORDER BY title,id",(user["id"],))]
        except ValueError as exc: raise HTTPException(404,"Artifact not available") from exc
        return page(viewer_markup(a,items,sources,action_items,action_sources,action_hubs,scripts.admin_list(user["id"],artifact_id),scripts.admin_list_proposals(user["id"],artifact_id)),dashboard=True,headers=PAGE_HEADERS)

    @app.get("/dashboard/artifact/{artifact_id}/bind",response_class=HTMLResponse)
    def pick_fields(request:Request,artifact_id:str,channel_id:str):
        user=current(request)
        if not user: return RedirectResponse("/login",303)
        try:
            with r.transaction() as c:
                a=r.resource(c,user["id"],artifact_id)
            sources=bindings.admin_schema_sources(user["id"],artifact_id)
            source=next((ch for ch in sources if ch["id"]==channel_id),None)
            if source is None: raise ValueError("Channel schema not available")
            return page(binding_picker(a,source,bindings.admin_bindings(user["id"],artifact_id)),dashboard=True,headers=PAGE_HEADERS)
        except ValueError as exc: raise HTTPException(404,"Channel schema not available") from exc

    @app.post("/dashboard/artifact-schema-binding")
    async def save_schema_binding(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        form=parse_qs((await request.body()).decode())
        def field(name,default=""): return form.get(name,[default])[0]
        try:
            paths=form.get("path",[])
            mapping={field("output:"+path):path for path in paths}
            if len(mapping)!=len(paths): raise ValueError("Output names must be unique")
            alias=field("alias")
            bindings.admin_bind_schema(user["id"],field("artifact_id"),field("channel_id"),alias,mapping,int(field("schema_version")),
                int(field("record_limit","10")),int(field("revision:"+alias,"0")))
        except ValueError as exc:
            return page("<section data-resource-activity='artifacts'><a class='resource-back' href='/dashboard/artifacts'>← Artifacts</a><div class='panel'><h1>Binding not saved</h1><p role='alert'>"+html.escape(str(exc))+"</p><p>Go back to revise the fields or reload if the schema changed.</p></div></section>",dashboard=True,status_code=400,headers=PAGE_HEADERS)
        return RedirectResponse("/dashboard/artifact/"+field("artifact_id"),303)

    @app.get("/dashboard/artifact/{artifact_id}/state")
    def get_state(request:Request,artifact_id:str,known_version:int=-1):
        user=current(request)
        if not user: raise HTTPException(401)
        try: payload,etag=state(user["id"],artifact_id,known_version,[str(request.base_url),os.getenv("PUBLIC_URL","")])
        except ValueError as exc: raise HTTPException(404,"Artifact not available") from exc
        headers=HEADERS|{"ETag":etag}
        if known_version==payload["version"] and request.headers.get("if-none-match")==etag:
            return Response(status_code=304,headers=headers)
        return JSONResponse(payload,headers=headers)

    @app.get("/dashboard/artifact/{artifact_id}/script-widget/{alias}/{revision}")
    def get_script_widget(request:Request,artifact_id:str,alias:str,revision:int):
        # Authenticated top dashboard fetches inert bytes. The child never
        # needs a cookie/session/token, and direct navigation cannot execute it.
        user=current(request)
        if not user: raise HTTPException(401)
        try:
            with r.transaction() as c:
                a=r.resource(c,user["id"],artifact_id)
                if a["kind"]!="artifact": raise ValueError("Artifact not available")
                record=scripts.resolve(c,a,alias)
                rev=r.read_version(c,a,"owner",None)["revision"]
                parser=renderer.Template();parser.feed(rev["value"] if rev else "");parser.close()
                if not record or revision!=record["revision"] or alias not in parser.script_aliases:
                    raise ValueError("Script registration unavailable")
            content=script_document.document(record,[str(request.base_url),os.getenv("PUBLIC_URL","")])
        except ValueError:
            raise HTTPException(404,"Script registration unavailable") from None
        return Response(content,media_type="application/octet-stream",headers=HEADERS|{
            "Content-Disposition":"attachment; filename=widget.html",
            "Content-Security-Policy":"default-src 'none'; sandbox; frame-ancestors 'none'"})

    @app.post("/dashboard/artifact-script")
    async def manage_script_widget(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>300000:raise HTTPException(400,"Script manifest exceeds limit")
        form=parse_qs(raw.decode())
        def field(name,default=""):return form.get(name,[default])[0]
        rid=field("artifact_id")
        try:
            operation=field("operation")
            if operation=="approve_proposal":
                pending=next((x for x in scripts.admin_list_proposals(user["id"],rid) if x["proposal_id"]==field("proposal_id") and x["status"]=="pending"),None)
                if not pending:raise ValueError("Pending proposal unavailable")
                script_document.assert_external(pending,[str(request.base_url),os.getenv("PUBLIC_URL","")])
                scripts.admin_approve_proposal(user["id"],rid,field("proposal_id"))
            elif operation=="reject_proposal":
                scripts.admin_reject_proposal(user["id"],rid,field("proposal_id"))
            elif operation in ("revoke","set"):
                manifest=json.loads(field("manifest"));revision=int(field("expected_revision"))
                if not isinstance(manifest,dict):raise ValueError("Expected manifest object")
                if operation=="revoke":scripts.admin_revoke(user["id"],rid,manifest["alias"],revision)
                else:
                    if set(manifest)!={"alias","libraries","script","data_fields","asset_origins"}:raise ValueError("Invalid script manifest fields")
                    normalized=scripts.normalize(manifest["alias"],manifest["libraries"],manifest["script"],manifest["data_fields"],manifest["asset_origins"])
                    script_document.assert_external(normalized,[str(request.base_url),os.getenv("PUBLIC_URL","")])
                    scripts.admin_set(user["id"],rid,manifest["alias"],manifest["libraries"],manifest["script"],manifest["data_fields"],manifest["asset_origins"],revision)
            else:raise ValueError("Invalid operation")
        except (ValueError,KeyError,TypeError,UnicodeError,RecursionError) as exc:
            return page("<section data-resource-activity='artifacts'><a class='resource-back' href='/dashboard/artifacts'>← Artifacts</a><div class='panel'><h1>Script not saved</h1><p role='alert'>"+html.escape(str(exc))+"</p></div></section>",dashboard=True,status_code=400,headers=PAGE_HEADERS)
        return RedirectResponse("/dashboard/artifact/"+rid,303)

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

    @app.get("/dashboard/artifact/{artifact_id}/thumbnail/{key}")
    async def get_thumbnail(request:Request,artifact_id:str,key:str):
        user=current(request)
        if not user: raise HTTPException(401)
        def authorized_url():
            with r.transaction() as c:
                a=r.resource(c,user["id"],artifact_id)
                if a["kind"]!="artifact": raise ValueError("Artifact not available")
                rev=r.read_version(c,a,"owner",None)["revision"]
                refs=thumbnails.manifest(rev["value"] if rev else "",bindings.data(c,a))
                return next((url for url,token in refs.items() if token==key),None)
        try:
            url=authorized_url()
            if not url: raise ValueError("Thumbnail not available")
            result=await thumbnails.preview(user["id"],artifact_id,url)
            if not result or authorized_url()!=url: raise ValueError("Thumbnail not available")
        except ValueError:
            raise HTTPException(404,"Thumbnail not available") from None
        data,mime=result
        return Response(data,media_type=mime,headers=HEADERS|{"Content-Security-Policy":"default-src 'none'; sandbox"})

    @app.post("/dashboard/artifact/{artifact_id}/action")
    async def submit_action(request:Request,artifact_id:str):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        try:
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>8192: raise ValueError("Action payload too large")
            data=json.loads(raw)
            fields={"alias","action_revision","artifact_revision","question_id","question_revision","answer"}
            if not isinstance(data,dict) or set(data)!=fields: raise ValueError("Invalid action payload")
            if any(type(data[k]) is not int for k in ("action_revision","artifact_revision","question_revision")) or any(not isinstance(data[k],str) for k in ("alias","question_id","answer")):
                raise ValueError("Invalid action value")
            result=actions.submit(user["id"],artifact_id,**data)
        except (ValueError,UnicodeError,RecursionError) as exc:
            raise HTTPException(400,str(exc)) from exc
        return JSONResponse(result,headers=HEADERS)

    @app.post("/dashboard/artifact-action")
    async def manage_action(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        form=parse_qs((await request.body()).decode())
        def field(name,default=""): return form.get(name,[default])[0]
        rid=field("artifact_id")
        try:
            with r.transaction(True) as c:
                if field("operation")=="create":
                    a=r.resource(c,user["id"],rid)
                    i=r.resource(c,user["id"],field("input_channel_id"))
                    actions.propose(c,user["id"],user["id"],a,i,field("alias"),
                        field("output_channel_id") or None,field("output_hub_id") or None,admin=True)
                else:
                    actions.change(c,user["id"],user["id"],rid,field("alias"),int(field("revision")),field("operation"),admin=True)
        except ValueError as exc: raise HTTPException(400,str(exc)) from exc
        return RedirectResponse("/dashboard/artifact/"+rid,303)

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
