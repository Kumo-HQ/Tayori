"""Generate an isolated, inertly transferred document for a registered script.

The authenticated dashboard fetches this as inert bytes. The declarative
frame creates a local Blob, and can navigate a nested sandbox only to it.
There is no backend network proxy and no executable response on the app origin.
"""
import html
from urllib.parse import quote, urlsplit

MAX_DOCUMENT_BYTES = 256 * 1024
BRIDGE = r"""
(() => {
 let current=null;
 const listeners=new Set();
 const deliver=fn=>{try{fn(structuredClone(current))}catch(e){console.error('Widget data callback failed',e)}};
 Object.defineProperty(window,'TayoriWidget',{value:Object.freeze({
  get data(){return structuredClone(current)},
  subscribe(fn){if(typeof fn!=='function')throw TypeError('Expected callback');listeners.add(fn);if(current!==null)deliver(fn);return ()=>listeners.delete(fn)}
 }),writable:false,configurable:false});
 window.addEventListener('message',event=>{
  if(event.source!==parent || !event.data || event.data.type!=='tayori:widget-data')return;
  current=event.data.data;
  for(const fn of listeners)deliver(fn);
 });
 const notify=()=>parent.postMessage({type:'tayori:widget-height',height:Math.ceil(document.documentElement.scrollHeight)},'*');
 window.addEventListener('DOMContentLoaded',()=>{new ResizeObserver(notify).observe(document.body);notify();parent.postMessage({type:'tayori:widget-ready'},'*')});
})();
"""


def _data_script(code):
    # Data scripts are confined to the child. No nonce/hash CSP wildcard:
    # CSP hash authorization can otherwise be reused on an external SRI tag
    # by malicious script code to initiate a request before integrity checking.
    return "data:text/javascript;charset=utf-8," + quote(code, safe="")


def _origin(url):
    u=urlsplit(url)
    return (u.scheme.lower(),u.hostname.lower() if u.hostname else "",u.port or (443 if u.scheme=="https" else 80))


def assert_external(manifest, forbidden_origins=()):
    forbidden={_origin(u) for u in forbidden_origins if u}
    if any(_origin(entry["url"]) in forbidden for entry in manifest["libraries"]) or any(_origin(u) in forbidden for u in manifest["asset_origins"]):
        raise ValueError("Scripts and assets cannot access the Tayori origin")


def document(manifest, forbidden_origins=()):
    """Manifest is server-validated and separately approved by artifact owner."""
    assert_external(manifest,forbidden_origins)
    libraries=manifest["libraries"]
    assets=manifest["asset_origins"]
    exact_scripts=" ".join(entry["url"] for entry in libraries)
    asset_sources=" ".join(assets)
    # Every registered external entrypoint is integrity-pinned and anonymous.
    # Only exact script paths and data scripts are executable; assets are
    # browser-only network capabilities explicitly authorized by the owner.
    csp=(
        "default-src 'none'; script-src data:"+(" "+exact_scripts if exact_scripts else "")+
        "; style-src 'unsafe-inline'; img-src blob: data:"+(" "+asset_sources if asset_sources else "")+
        "; connect-src "+(asset_sources or "'none'")+
        "; font-src "+(asset_sources or "'none'")+
        "; media-src "+(asset_sources or "'none'")+
        "; frame-src 'none'; object-src 'none'; worker-src 'none'; base-uri 'none'; form-action 'none'"
    )
    e=lambda s:html.escape(s,quote=True)
    tags=[
        '<script src="'+e(_data_script(BRIDGE))+'"></script>'
    ]
    for entry in libraries:
        module=' type="module"' if entry["type"]=="module" else ""
        tags.append('<script'+module+' src="'+e(entry["url"])+'" integrity="'+e(entry["integrity"])+'" crossorigin="anonymous" referrerpolicy="no-referrer"></script>')
    # The custom program is a data: module; execution follows declared module
    # entries and cannot read the parent or browser's authentication storage.
    tags.append('<script type="module" src="'+e(_data_script(manifest["script"]))+'"></script>')
    result=(
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="referrer" content="no-referrer">'
        '<meta http-equiv="Content-Security-Policy" content="'+e(csp)+'">'
        '<style>html,body{margin:0;padding:0;max-width:100%;overflow-wrap:anywhere;font:14px/1.5 system-ui,sans-serif}*,*::before,*::after{box-sizing:border-box}img{max-width:100%}</style>'
        '</head><body><main id="app"></main>'+''.join(tags)+'</body></html>'
    )
    encoded=result.encode("utf-8")
    if len(encoded)>MAX_DOCUMENT_BYTES:
        raise ValueError("Script document exceeds its size limit")
    return encoded
