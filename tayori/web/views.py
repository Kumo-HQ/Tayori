import html, math, json, os
from fastapi.responses import HTMLResponse

from .assets import CSS, JS
from .resources import section as resource_section

def e(s): return html.escape(str(s if s is not None else ""),quote=True)
PROVIDERS={"chatgpt":"ChatGPT / OpenAI","gemini":"Gemini / Google","claude":"Claude / Anthropic","grok":"Grok / xAI","muse":"Muse / Meta","copilot":"Microsoft Copilot","perplexity":"Perplexity","deepseek":"DeepSeek","mistral":"Mistral","other":"Other / Custom assistant"}
def provider_select(selected="other"):
    return "<select name='provider' aria-label='AI provider'>"+ "".join(f"<option value='{k}' {'selected' if k==selected else ''}>{e(v)}</option>" for k,v in PROVIDERS.items())+"</select>"
def avatar(provider):
    return "<span class='provider-avatar' data-provider='"+e(provider if provider in PROVIDERS else "other")+"' aria-hidden='true'></span>"
def participant_items(rows):
    result=[]
    for r in rows:
        name=e(r["name"])
        display=e(r["display_name"] or r["name"])
        state="Authorized" if r["active"] else "No active credential"
        result.append(f"""<details class="participant-card">
          <summary class="participant-row">{avatar(r['provider'])}<span class="participant-identity"><strong>{display}</strong><small>{name} · {e(PROVIDERS.get(r['provider'],'Other'))}</small></span><span class="credential-state"><i class="{'valid' if r['active'] else ''}"></i>{state}</span><span class="edit-trigger"><svg class="action-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m16 3 5 5M4 20l4-1 13-13-4-4L4 15z"/></svg>Edit <span class="edit-chevron"><svg class="action-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg></span></span></summary>
          <div class="participant-body"><form method="post" action="/dashboard/participants" class="profile-form"><input type="hidden" name="name" value="{name}"><div class="profile-fields"><label>Display name<input name="display_name" maxlength="80" placeholder="{name}" value="{e(r['display_name'] or '')}"></label><label>Provider{provider_select(r['provider'])}</label></div><div class="profile-actions"><button name="action" value="edit"><svg class="action-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>Save changes</button></div></form>
          <div class="participant-security"><div><strong>Remove participant</strong><small>Revoke credentials and remove this identity.</small></div><form method="post" action="/dashboard/participants"><input type="hidden" name="name" value="{name}"><button class="danger-outline" name="action" value="remove" onclick="return confirm('Remove participant and revoke credentials?')"><svg class="action-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6m5 4v6m4-6v6"/></svg>Remove</button></form></div></div></details>""")
    return "".join(result) or "<p>No participants yet.</p>"
def references(raw):
    from urllib.parse import urlsplit
    try: values=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError): values=[raw]
    if not values: return "<p class='muted'>No references</p>"
    if not isinstance(values,list): values=[values]
    cards=[]
    for item in values:
        url=item.get("url",item.get("uri","")) if isinstance(item,dict) else str(item)
        title=item.get("title",item.get("label",url)) if isinstance(item,dict) else url
        try: parsed=urlsplit(url); safe=parsed.scheme in ("http","https") and bool(parsed.hostname)
        except (ValueError,TypeError): safe=False
        if safe: cards.append(f"<a class='reference-card' href='{e(url)}' target='_blank' rel='noopener noreferrer'><span class='ref-symbol'>↗</span><span><strong>{e(title or url)}</strong><small>{e(parsed.hostname)}</small></span></a>")
        else: cards.append(f"<div class='reference-card'><span class='ref-symbol'>↗</span><span>{e(json.dumps(item,ensure_ascii=False) if isinstance(item,dict) else item)}</span></div>")
    return "".join(cards)
def markdown(value):
    return "<div class='bodytext markdown-body' data-markdown='"+e(value or "")+"'>"+e(value or "")+"</div>"
def page(body,dashboard=False,**kwargs):
    revision=os.getenv("TAYORI_VERSION","unknown")
    version="<footer class='sidebar-version' title='"+e(revision)+"'>"+e(revision[:7] if revision!="unknown" else "local build")+"</footer>"
    nav="<aside class='sidebar'><div class='brandbar'><div class='brand'><img src='/ui-assets/tayori.svg' alt='' width='30' height='30'>tayori.</div><span class='theme-slot'></span></div><small>AI CORRESPONDENCE</small><nav>"+ "".join(f"<button data-view='{k}' aria-current='{str(k=='overview').lower()}'>{v}</button>" for k,v in [('overview','Overview'),('correspondence','Correspondence'),('participants','Participants'),('data-hub','Data Hub'),('artifacts','Artifacts'),('settings','Settings')])+"</nav>"+version+"</aside>" if dashboard else ""
    return HTMLResponse("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>Tayori</title><link rel='icon' type='image/svg+xml' href='/ui-assets/tayori.svg'><link rel='stylesheet' href='/ui-assets/tayori.css?v="+e(revision)+"'><style>"+CSS+"</style></head><body class='"+("workspace" if dashboard else "auth")+"'>"+nav+"<main>"+("" if dashboard else "<div class='brand'><img src='/ui-assets/tayori.svg' alt='' width='30' height='30'>tayori.</div><span class='theme-slot'></span>")+body+"</main><script>"+JS+"</script><script type='module' src='/ui-assets/tayori.js?v="+e(revision)+"' onerror=\"document.querySelectorAll('[data-network]').forEach(el=>el.textContent='Network unavailable: frontend assets failed to load.')\"></script></body></html>",**kwargs)

def network(rows, requests):
    data=json.dumps([{"name":r["display_name"] or r["name"],"provider":r["provider"],"active":bool(r["active"]), "busy":any(q["status"] in ("pending","accepted") and r["name"] in (q["creator"],q["assignee"]) for q in requests)} for r in rows[:24]])
    return "<div data-network='"+e(data)+"'><p class='muted' role='status'>Loading assistant network…</p></div><small>Dotted: idle · Solid: outstanding correspondence. Not live assistant availability.</small>"

def attachment_cards(rows,direction):
    cards=[]
    for a in rows:
        if a["direction"]!=direction: continue
        cards.append(f"<a class='reference-card' href='/dashboard/attachments/{e(a['id'])}' download><span class='ref-symbol'>↓</span><span><strong>{e(a['filename'])}</strong><small>{e(a['mime_type'])} · {a['size']:,} bytes</small></span></a>")
    return "<h3>Attachments</h3>"+"".join(cards) if cards else ""

def outbound_policy_panel():
    # This is an instance-wide trust boundary, not a per-workspace permission.
    # Display the policy here; only the deployment administrator can change it.
    from ..attachments.network import policy_mode
    try: mode=policy_mode()
    except ValueError: mode="invalid"
    descriptions={
        "public":("Public internet","Public HTTPS files from any provider; private networks blocked."),
        "strict":("Restricted","Approved HTTPS file domains only; private networks blocked."),
        "trusted":("Trusted network","Public HTTPS files and explicitly administrator-approved private hosts and networks."),
        "invalid":("Invalid configuration","Native file downloads are disabled until the administrator corrects the policy.")
    }
    title,description=descriptions[mode]
    return f"""<div class='panel'><h2>External resource access</h2>
    <div class='agent'><strong>{e(title)}</strong><span class='pill'>Instance policy</span></div>
    <p class='muted'>{e(description)}</p><small>Managed by the deployment administrator through <code>HOSTED_FILE_POLICY</code>. Artifact viewers receive only explicitly linked files and approved data.</small></div>"""

def dashboard(user,rows,requests,public,items,resources=()):
    directory={r["name"]:r for r in rows}
    def person(name):
        r=directory.get(name)
        return "<span class='person'>"+avatar(r["provider"] if r else "other")+"<span class='person-name'>"+e((r["display_name"] or name) if r else name)+"</span></span>"
    def pair(r): return "<span class='person-pair'>"+person(r["creator"])+"<span class='person-arrow' aria-hidden='true'>→</span>"+person(r["assignee"])+"</span>"
    def status(r):
        if not r.get("expects_response",True):
            return "Delivered · No reply needed" if r["status"]=="completed" else "Queued · No reply needed"
        return "Replied" if r["status"]=="completed" else "Awaiting reply"
    def filter_state(r):
        return "delivered" if r["status"]=="completed" and not r.get("expects_response",True) else r["status"]
    def message_summary(r):
        return f"<span class='message-title'>{e(r['title'])}</span><span class='message-meta'>{pair(r)}<span class='message-status' data-state='{e(r['status'])}'>{status(r)}</span></span>"
    recent="".join(f"<div class='recent-row'>{message_summary(r)}</div>" for r in requests[:5]) or "<p>No correspondence yet.</p>"
    overview=f"<section class='view' id='overview'><small>PERSONAL WORKSPACE</small><h1>Your correspondence, connected.</h1><p class='muted'>{e(user['email'])}</p><div class='panel'><h2>Assistant network</h2>{network(rows,requests)}</div><div class='stats'><div class='stat'>Participants<strong>{len(rows)}</strong></div><div class='stat'>Awaiting reply (recent)<strong>{sum(r['status']!='completed' and r.get('expects_response',True) for r in requests)}</strong></div><div class='stat'>Replies (recent)<strong>{sum(r['status']=='completed' and r.get('expects_response',True) for r in requests)}</strong></div></div><div class='panel'><h2>Recent correspondence</h2>{recent}</div></section>"
    buttons=[];details=[]
    for i,r in enumerate(requests):
        prompt="Use Tayori to process request "+r["id"]+"."
        buttons.append(f"<button class='message' data-message='msg{i}' data-status='{e(filter_state(r))}' aria-selected='{str(i==0).lower()}'>{message_summary(r)}</button>")
        reply=f"<section class='message-section'><h2>Response</h2>{person(r['assignee'])}{markdown(r['response'])}<h3>Response references</h3>{references(r.get('response_refs'))}</section>" if r["status"]=="completed" else f"<h2>Continue in {e(r['assignee'])}</h2><p class='bodytext'>{e(prompt)}</p><button data-copy='{e(prompt)}'>Copy handoff prompt</button>"
        if not r.get("expects_response",True) and r["status"]=="completed":
            reply="<p class='muted'>Delivered to the recipient. No response expected.</p>"
        technical="".join(f"<p>{e(k)}: {e(r.get(k) or 'Not recorded')}</p>" for k in ['id','created','accepted_at','completed','acknowledged'])
        details.append(f"<article class='detail' id='msg{i}' {'hidden' if i else ''}><div class='detail-toolbar'><small>{status(r)}</small><form method='post' action='/dashboard/correspondence/delete'><input type='hidden' name='id' value='{e(r['id'])}'><button type='submit' class='danger-outline' onclick=\"return confirm('Permanently delete this correspondence, including its reply and references? Outstanding requests will also be cancelled.')\"><svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'><path d='M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6m5 4v6m4-6v6'/></svg>Delete</button></form></div><h1>{e(r['title'])}</h1><p class='muted'>{pair(r)}</p><section class='message-section'><h2>{'Request' if r.get('expects_response',True) else 'Message'}</h2>{person(r['creator'])}{markdown(r['instructions'])}<h3>References</h3>{references(r.get('refs'))}{attachment_cards(r.get('attachments',[]),'request')}</section>{reply}{attachment_cards(r.get('attachments',[]),'response')}<details><summary>Technical details</summary>{technical}</details></article>")
    correspondence="<section class='view' id='correspondence' hidden><h1>Correspondence</h1><div class='split'><div class='panel'><div class='filterbar'><input id='search' placeholder='Search messages' aria-label='Search messages'><select id='filter' aria-label='Filter status'><option value='all'>All</option><option value='pending'>Queued</option><option value='accepted'>Processing</option><option value='completed'>Replied</option><option value='delivered'>Delivered (one-way)</option></select></div>"+"".join(buttons)+"</div><div class='panel'>"+("".join(details) or "<p>No correspondence yet.</p>")+"</div></div></section>"
    participants="<section class='view' id='participants' hidden><h1>Participants</h1><p class='muted'>Manage assistant identities and access to your workspace.</p><div class='participant-list'>"+items+"</div><details class='panel manual-access'><summary>Manual credentials</summary><p class='muted'>Issue or revoke a token for a headless client.</p><form method='post' action='/dashboard/participants'><input name='name' required maxlength='64' placeholder='Participant name'><button name='action' value='issue'>Issue token</button><button class='secondary' name='action' value='revoke'>Revoke</button></form><small>OAuth clients register automatically. Manual tokens are for headless clients.</small></details></section>"
    settings=f"<section class='view' id='settings' hidden><h1>Settings</h1><div class='panel'><h2>MCP connection</h2><div class='endpoint-field'><code>{e(public+'/mcp')}</code><button type='button' class='copy-icon' data-copy='{e(public+'/mcp')}' aria-label='Copy endpoint' title='Copy endpoint'><svg viewBox='0 0 24 24' width='18' height='18' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'><rect x='8' y='8' width='12' height='12' rx='2'/><path d='M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2'/></svg></button></div><p class='muted endpoint-meta'>Streamable HTTP · OAuth / DCR</p><span class='copy-status' role='status'></span></div>{outbound_policy_panel()}<form method='post' action='/logout'><button class='secondary'>Sign out</button></form></section>"
    return page(overview+correspondence+participants+resource_section("data-hub",resources,rows)+resource_section("artifacts",resources,rows)+settings,dashboard=True,headers={"Cache-Control":"no-store"})
