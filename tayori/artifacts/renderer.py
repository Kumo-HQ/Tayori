"""Declarative dashboard renderer. Only Tayori's runtime executes in an opaque iframe."""
import html
import re
import secrets
from html.parser import HTMLParser
from urllib.parse import urlsplit

ALLOWED = frozenset("main section article aside header footer nav div span a p h1 h2 h3 h4 h5 h6 strong b em i u s small mark sub sup blockquote pre code ul ol li dl dt dd table caption colgroup col thead tbody tfoot tr th td figure figcaption details summary hr br img progress meter template".split())
VOID = frozenset(("hr","br","img","col"))
DISCARD = frozenset("script iframe object embed svg math noscript xmp textarea title noembed noframes plaintext select button form audio video canvas".split())
ATTR = frozenset("class id style title role aria-label aria-hidden alt width height colspan rowspan scope open max min value low high optimum data-tayori-text data-tayori-repeat data-tayori-value data-tayori-image data-tayori-image-field data-tayori-thumbnail data-tayori-thumbnail-field data-tayori-action data-tayori-question-id".split())
SCRIPT_ALIAS = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,47}\Z")
IMAGE_ID = re.compile(r"[0-9a-f-]{36}\Z")

def safe_css(css):
    """Conservative resource-free CSS subset. Reject, rather than rewrite, suspicious blocks.

    CSS escapes and comments can obfuscate URL-bearing functions. CSP remains
    the independent browser-side backstop. Raster images use the img element.
    """
    if "<" in css or "\\" in css:
        return False
    # Strip comments and whitespace only for inspection; preserve original styling.
    normalized=re.sub(r"/\*.*?\*/","",css,flags=re.S).lower()
    compact=re.sub(r"\s+","",normalized)
    if any(term in compact for term in ("url(", "image-set(", "image(", "src(")):
        return False
    allowed={"media","supports","container","keyframes","-webkit-keyframes","layer","starting-style","property"}
    return all(at in allowed for at in re.findall(r"@([a-z-]+)",normalized))

def safe_link(url):
    """User-initiated HTTPS navigation only; no credentials or ambiguous syntax."""
    if not isinstance(url,str) or len(url)>2048 or not url.lower().startswith("https://"):
        return False
    if any(ord(c)<=32 or ord(c)==127 or c.isspace() or c=="\\" for c in url):
        return False
    try:
        parsed=urlsplit(url)
        return bool(parsed.hostname and parsed.username is None and parsed.password is None
                    and (parsed.port is None or 1<=parsed.port<=65535))
    except (ValueError,UnicodeError):
        return False


class Template(HTMLParser):
    """Reconstruct allowed HTML; only validated HTTPS anchor navigation is permitted."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.output=[]
        self.stack=[]
        self.discard=[]
        self.in_style=False
        self.styles=[]
        self.css=[]
        self.script_aliases=set()

    def handle_starttag(self,tag,attrs):
        if self.discard:
            if tag in DISCARD and tag not in ("embed",): self.discard.append(tag)
            return
        if self.in_style: return
        if tag in DISCARD:
            if tag not in ("embed",): self.discard.append(tag)
            return
        if tag=="style":
            self.in_style=True
            self.css=[]
            return
        if tag not in ALLOWED: return
        safe={}
        for k,v in attrs:
            if k in ATTR and v is not None and (k!="style" or safe_css(v)): safe[k]=v
        if tag=="div":
            alias=dict(attrs).get("data-tayori-script-widget")
            if alias and SCRIPT_ALIAS.fullmatch(alias) and alias not in ("__proto__","constructor","prototype"):
                safe["data-tayori-script-widget"]=alias
                self.script_aliases.add(alias)
                for key in ("data-tayori-action","data-tayori-question-id","data-tayori-repeat","data-tayori-text"):
                    safe.pop(key,None)
        if tag=="a":
            raw=dict(attrs)
            if raw.get("data-tayori-href-field"):
                safe["data-tayori-href-field"]=raw["data-tayori-href-field"]
            elif safe_link(raw.get("href")):
                safe["href"]=raw["href"]
            # Never honor author-supplied target, rel, download, ping or referrer policy.
            safe.update(target="_blank",rel="noopener noreferrer",referrerpolicy="no-referrer")
        if tag=="img" and not (IMAGE_ID.fullmatch(safe.get("data-tayori-image","")) or safe.get("data-tayori-image-field") or safe.get("data-tayori-thumbnail") or safe.get("data-tayori-thumbnail-field")): return
        self.output.append("<"+tag+"".join(" "+k+'="'+html.escape(v,quote=True)+'"' for k,v in safe.items())+">")
        if tag not in VOID: self.stack.append(tag)

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID: self.handle_endtag(tag)

    def handle_endtag(self,tag):
        if self.discard:
            if tag==self.discard[-1]: self.discard.pop()
            return
        if self.in_style:
            if tag=="style":
                self.in_style=False
                css="".join(self.css)
                # Never emit a raw HTML delimiter inside the style element.
                if safe_css(css): self.styles.append(css)
            return
        if tag in self.stack:
            while self.stack:
                end=self.stack.pop()
                self.output.append("</"+end+">")
                if end==tag: break

    def handle_data(self,data):
        if self.discard: return
        if self.in_style: self.css.append(data)
        else: self.output.append(html.escape(data,quote=False))

    def result(self):
        return "".join(self.output)+"".join("</"+tag+">" for tag in reversed(self.stack)), "\n".join(self.styles)

# No dynamic HTML insertion from channel data. Template clones and textContent only.
RUNTIME = r"""
(() => {
  const root = document.body;
  const own = (o, key) => o !== null && typeof o === 'object' && Object.prototype.hasOwnProperty.call(o,key);
  const path = (obj, key) => key.split('.').reduce((o,k) => own(o,k) ? o[k] : undefined,obj);
  const text = v => v === undefined || v === null ? '—' : typeof v === 'object' ? '—' : String(v);
  const elements = (node,selector) => [...node.querySelectorAll(selector)];
  const repeaters = new Map();
  const images = new Map();
  function updateImages(incoming) {
    for (const [id,url] of images) if (!Object.prototype.hasOwnProperty.call(incoming,id)) {
      URL.revokeObjectURL(url); images.delete(id);
    }
    for (const [id,blob] of Object.entries(incoming)) {
      if (!images.has(id) && blob instanceof Blob) images.set(id,URL.createObjectURL(blob));
    }
    for (const el of elements(root,'img[data-tayori-image]')) {
      const url=images.get(el.getAttribute('data-tayori-image'));
      if(url) {if(el.getAttribute('src')!==url) el.src=url;}
      else el.removeAttribute('src');
    }
  }
  for (const host of elements(root,'[data-tayori-repeat]')) {
    const template = [...host.children].find(e=>e.tagName==='TEMPLATE');
    if (template) repeaters.set(host,template.content.cloneNode(true));
  }
  const thumbnails = new Map();
  let thumbnailRefs = Object.create(null);
  const pending = new Set();
  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const el = entry.target;
      observer.unobserve(el);
      const key = el.dataset.thumbnailKey;
      if (key && !pending.has(key) && !thumbnails.has(key)) {
        pending.add(key);
        parent.postMessage({type:'tayori:thumbnail-request',key},'*');
      }
    }
  }, {rootMargin:'100px'});
  function fillThumbnails(node, values) {
    for (const el of elements(node,'img[data-tayori-thumbnail],img[data-tayori-thumbnail-field]')) {
      const field=el.getAttribute('data-tayori-thumbnail-field');
      const url=field ? path(values,field) : el.getAttribute('data-tayori-thumbnail');
      const key=typeof url==='string' && own(thumbnailRefs,url) ? thumbnailRefs[url] : '';
      el.dataset.thumbnailKey=key;
      el.removeAttribute('src');
      el.loading='lazy';
    }
  }
  function showThumbnails() {
    observer.disconnect();
    for (const el of elements(root,'img[data-thumbnail-key]')) {
      const key=el.dataset.thumbnailKey;
      if (thumbnails.has(key)) el.src=thumbnails.get(key);
      else if(key) observer.observe(el);
    }
  }
  function fillImages(node, values) {
    fillThumbnails(node,values);
    for (const el of elements(node,'img[data-tayori-image-field]')) {
      const id=path(values,el.getAttribute('data-tayori-image-field'));
      if(typeof id==='string' && /^[0-9a-f-]{36}$/.test(id)) el.setAttribute('data-tayori-image',id);
      else {el.removeAttribute('data-tayori-image');el.removeAttribute('src');}
    }
  }
  function fillLinks(node, values) {
    for (const el of elements(node,'a[data-tayori-href-field]')) {
      const value=path(values,el.getAttribute('data-tayori-href-field'));
      el.removeAttribute('href');
      if(typeof value!=='string' || value.length>2048 || !/^https:\/\//i.test(value) || /[\s\x00-\x20\x7f\\]/u.test(value))continue;
      try{
        const dest=new URL(value);
        if(dest.protocol==='https:' && dest.hostname && !dest.username && !dest.password && dest.port!=='0')el.href=dest.href;
      }catch{}
    }
  }
  function fill(node, values) {
    fillLinks(node,values);
    fillImages(node,values);
    for (const el of elements(node,'[data-tayori-text]')) {
      if (el.closest('template') || repeaters.has(el)) continue;
      el.textContent=text(path(values,el.getAttribute('data-tayori-text')));
    }
    for (const el of elements(node,'[data-tayori-value]')) {
      if (!['PROGRESS','METER'].includes(el.tagName)) continue;
      const value=path(values,el.getAttribute('data-tayori-value'));
      if (typeof value==='number' && Number.isFinite(value)) el.value=value;
      else if (el.tagName==='PROGRESS') el.removeAttribute('value');
      else el.value=0;
    }
  }
  // Controls are created only from server-supplied, authorized question metadata.
  const actionViews=new Map();
  function renderActions(actions, artifactRevision) {
    for(const host of elements(root,'[data-tayori-action]')){
      const alias=host.getAttribute('data-tayori-action');
      const binding=own(actions,alias)?actions[alias]:null;
      // A question-specific host is a presentation selector, never a new grant.
      // Both server state and submission still require the existing authorized binding.
      const questionId=host.getAttribute('data-tayori-question-id');
      const fingerprint=JSON.stringify([binding,artifactRevision,questionId]);
      if(actionViews.get(host)===fingerprint)continue;
      actionViews.set(host,fingerprint);
      host.replaceChildren();
      if(!binding || binding.status!=='ready'){
        const note=document.createElement('p');note.textContent='Action unavailable · awaiting authorization';host.append(note);continue;
      }
      const questions=questionId===null ? binding.questions :
        binding.questions.filter(q=>q.question_id===questionId);
      for(const q of questions){
        const group=document.createElement('section');group.className='tayori-question';
        group.dataset.questionId=q.question_id;
        const title=document.createElement('p');title.textContent=q.question;group.append(title);
        const row=document.createElement('div');row.className='tayori-choices';
        const note=document.createElement('small');note.setAttribute('role','status');
        if(q.answered!==null)note.textContent='Recorded: '+q.answered;
        for(const answer of q.options){
          const button=document.createElement('button');button.type='button';button.textContent=answer;
          button.disabled=q.answered!==null;
          button.addEventListener('click',event=>{
            if(!event.isTrusted || button.disabled)return;
            parent.postMessage({type:'tayori:artifact-action',alias,action_revision:binding.revision,
               artifact_revision:artifactRevision,question_id:q.question_id,question_revision:q.question_revision,answer},'*');
          });
          row.append(button);
        }
        group.append(row,note);host.append(group);
      }
      if(!questions.length){const note=document.createElement('p');note.textContent=questionId===null?'No questions available':'Question unavailable';host.append(note);}
    }
    for(const host of actionViews.keys())if(!host.isConnected)actionViews.delete(host);
  }
  // Untrusted widget code runs only inside an independent opaque sandbox.
  // It never shares this frame's action/thumbnail bridge or receives all data.
  const scriptViews=new Map();
  const sendScriptData=entry=>entry.frame.contentWindow?.postMessage({type:'tayori:widget-data',data:entry.data},'*');
  function renderScriptWidgets(widgets){
    const remove=entry=>{entry.frame.remove();URL.revokeObjectURL(entry.url)};
    for(const [host,entry] of scriptViews) if(!host.isConnected){remove(entry);scriptViews.delete(host);}
    const seen=new Set();
    for(const host of elements(root,'div[data-tayori-script-widget]')){
      if(host.closest('template'))continue;
      const alias=host.getAttribute('data-tayori-script-widget');
      const spec=!seen.has(alias)&&seen.size<8&&own(widgets,alias)?widgets[alias]:null;
      seen.add(alias);
      const previous=scriptViews.get(host);
      if(!spec || !(spec.blob instanceof Blob) || spec.blob.size>262144){
        if(previous){remove(previous);scriptViews.delete(host);}
        if(!host.querySelector('[data-tayori-widget-unavailable]')){
          const note=document.createElement('p');note.setAttribute('data-tayori-widget-unavailable','');note.textContent='Script widget unavailable · awaiting script registration';host.replaceChildren(note);
        }
        continue;
      }
      const key=JSON.stringify([spec.revision,spec.access_key]);
      if(previous && previous.key===key){
        const next=JSON.stringify(spec.data);if(previous.fingerprint!==next){previous.data=spec.data;previous.fingerprint=next;sendScriptData(previous);}
        continue;
      }
      if(previous)remove(previous);
      const child=document.createElement('iframe');
      child.title='Script widget: '+alias;
      child.setAttribute('sandbox','allow-scripts');
      child.setAttribute('referrerpolicy','no-referrer');
      child.setAttribute('allow',"camera 'none'; microphone 'none'; geolocation 'none'; payment 'none'; usb 'none'; serial 'none'; clipboard-read 'none'; clipboard-write 'none'");
      child.style.cssText='display:block;width:100%;height:480px;min-height:100px;border:0';
      const entry={key,frame:child,url:URL.createObjectURL(spec.blob),data:spec.data,fingerprint:JSON.stringify(spec.data)};
      scriptViews.set(host,entry);
      child.addEventListener('load',()=>{if(scriptViews.get(host)===entry)sendScriptData(entry)});
      child.src=entry.url;host.replaceChildren(child);
    }
  }
  window.addEventListener('message',event=>{
    if(!event.data)return;
    if(event.source!==parent){
      // Accept only bounded layout hints from the exact registered child.
      if(event.origin!=='null') return;
      for(const [host,entry] of scriptViews) if(event.source===entry.frame.contentWindow && host.isConnected){
        if(event.data.type==='tayori:widget-ready')sendScriptData(entry);
        if(event.data.type==='tayori:widget-height' && typeof event.data.height==='number' && Number.isFinite(event.data.height))
          entry.frame.style.height=Math.max(100,Math.min(1800,event.data.height))+'px';
        break;
      }
      return;
    }
    if(event.data.type==='tayori:thumbnail-result'){
      const {key,blob}=event.data;
      if(!(blob instanceof Blob)){
        setTimeout(()=>{pending.delete(key);showThumbnails();},30000);
        return;
      }
      pending.delete(key);
      if(Object.values(thumbnailRefs).includes(key) && blob instanceof Blob && !thumbnails.has(key)){
        thumbnails.set(key,URL.createObjectURL(blob));showThumbnails();
      }
      return;
    }
    if(event.data.type!=='tayori:artifact-data')return;
    thumbnailRefs=event.data.thumbnails || {};
    const allowed=new Set(Object.values(thumbnailRefs));
    for(const [key,url] of thumbnails)if(!allowed.has(key)){URL.revokeObjectURL(url);thumbnails.delete(key);}
    for(const key of pending)if(!allowed.has(key))pending.delete(key);
    const values=Object.create(null);
    for (const [alias, binding] of Object.entries(event.data.bindings || {})) {
      if (binding.status==='ready' || binding.status==='empty') values[alias]=binding.data;
    }
    fillImages(root,values);
    fillLinks(root,values);
    for (const [host, template] of repeaters) {
      const items=path(values,host.getAttribute('data-tayori-repeat'));
      const children=document.createDocumentFragment();
      for (const item of (Array.isArray(items)?items.slice(0,20):[])) {
        const clone=template.cloneNode(true);
        fill(clone,Object.assign(Object.create(null),values,{item}));
        children.append(clone);
      }
      host.replaceChildren(children);
    }
    // Fill non-repeated fields without overwriting item-bound children.
    for (const el of elements(root,'[data-tayori-text],[data-tayori-value]')) {
      if (el.closest('[data-tayori-repeat]')) continue;
      const key=el.getAttribute('data-tayori-text');
      if(key!==null) el.textContent=text(path(values,key));
      if(['PROGRESS','METER'].includes(el.tagName) && el.hasAttribute('data-tayori-value')) {
        const value=path(values,el.getAttribute('data-tayori-value'));
        if(typeof value==='number' && Number.isFinite(value)) el.value=value;
        else if(el.tagName==='PROGRESS') el.removeAttribute('value');
        else el.value=0;
      }
    }
    updateImages(event.data.images || {});
    showThumbnails();
    renderActions(event.data.actions || {},event.data.artifactRevision);
    renderScriptWidgets(event.data.scriptWidgets || {});
    document.documentElement.dataset.theme=event.data.theme==='dark'?'dark':'light';
  });
})();
"""

def document(source,script_urls=(),asset_origins=()):
    parser=Template()
    parser.feed(source or "")
    parser.close()
    body,css=parser.result()
    nonce=secrets.token_urlsafe(24)
    # Blob documents created in the opaque frame inherit this CSP. Only
    # explicitly registered scripts/assets are admitted, and each child adds
    # its own narrower independent policy. Authored HTML still cannot insert
    # script/iframe tags or handlers in this trusted declarative frame.
    child_src='blob:' if parser.script_aliases else "'none'"
    script_src=" ".join(["data:",*script_urls]) if parser.script_aliases else ""
    assets=" ".join(asset_origins) if parser.script_aliases else ""
    image_src="blob:"+(" data: "+assets if parser.script_aliases else "")
    network_src=assets or "'none'"
    csp=f"default-src 'none'; script-src 'nonce-{nonce}' {script_src}; style-src 'unsafe-inline'; img-src {image_src}; font-src {network_src}; media-src {network_src}; connect-src {network_src}; object-src 'none'; worker-src 'none'; frame-src {child_src}; base-uri 'none'; form-action 'none'"
    # This document is only assigned to an iframe with sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox", never served as same-origin HTML.
    return ("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><meta name='referrer' content='no-referrer'>"
            "<meta http-equiv='Content-Security-Policy' content=\""+html.escape(csp,quote=True)+"\">"
            "<style>:root{color-scheme:light dark;--ink:#263b50;--surface:#f5f8fb;--accent:#315f91}"
            ":root[data-theme=dark]{color-scheme:dark;--ink:#dce7f5;--surface:#182635;--accent:#a6c8ef}"
            "html{background:var(--surface);color:var(--ink)}body{margin:0;padding:20px;font:15px/1.5 system-ui,sans-serif;overflow-wrap:anywhere}"
            "*,*::before,*::after{box-sizing:border-box}a[href]{color:var(--accent);text-decoration:underline}a[href]:focus-visible{outline:2px solid var(--accent);outline-offset:3px}img{max-width:100%;height:auto}img[data-thumbnail-key]{min-height:1px;min-width:1px}table{width:100%;border-collapse:collapse}th,td{padding:8px;text-align:left}progress,meter{max-width:100%;accent-color:var(--accent)}"
            ".tayori-question{margin:12px 0;padding:16px;border:1px solid var(--accent);border-radius:12px}.tayori-question p{margin:0 0 12px}.tayori-choices{display:flex;flex-wrap:wrap;gap:8px}.tayori-choices button{font:inherit;color:var(--surface);background:var(--accent);border:1px solid var(--accent);border-radius:8px;min-height:44px;padding:8px 18px;cursor:pointer}.tayori-choices button:disabled{opacity:.65;cursor:default}.tayori-choices button:focus-visible{outline:2px solid var(--ink);outline-offset:3px}.tayori-question small{display:block;margin-top:8px}"
            +css+"</style></head><body>"+(body or "<p>No artifact source yet. Ask an authorized agent to create a dashboard.</p>")
            +"<script nonce=\""+nonce+"\">"+RUNTIME+"</script></body></html>")
