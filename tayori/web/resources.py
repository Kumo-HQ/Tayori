"""Resource dashboard creation, collaborator roster and human-readable activity."""
import html
import json
from ..resources.service import USER_OWNER

def e(value):
    return html.escape(str(value if value is not None else ""),quote=True)

PLUS = """<svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' aria-hidden='true'><path d='M12 5v14M5 12h14'/></svg>"""
CHEVRON = """<svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' aria-hidden='true'><path d='m6 9 6 6 6-6' stroke-linecap='round' stroke-linejoin='round'/></svg>"""
SCHEMA_EXAMPLE = json.dumps({"type":"object","properties":{"cpu":{"type":"number","minimum":0,"maximum":100}},"required":["cpu"],"additionalProperties":False},indent=2)
ROLES=(("blocked","No access"),("viewer","Viewer"),("contributor","Contributor"),("editor","Editor"),("assigner","Assigner"))

def person_label(name,directory):
    if name==USER_OWNER: return "You"
    p=directory.get(name)
    return (p.get("display_name") or name) if p else name or "Unassigned"

def person(name,directory):
    from .views import avatar
    p=directory.get(name,{})
    label=person_label(name,directory)
    icon=avatar(p.get("provider","other")) if name!=USER_OWNER else "<span class='resource-user-avatar' aria-hidden='true'>You</span>"
    return f"<span class='resource-person'>{icon}<span><strong>{e(label)}</strong>{f'<small>{e(name)}</small>' if name!=USER_OWNER and name!=label else ''}</span></span>"

def options_for(directory,owner=None):
    return "".join(f"<option value='{e(name)}'>{e(person_label(name,directory))}</option>" for name in directory if name!=owner)

def roster(directory,grants=None,owner=None,creating=False):
    grants=grants or {}
    lines=[]
    for name in directory:
        if name==owner:
            lines.append(f"<div class='resource-member'>{person(name,directory)}<span class='resource-role-label'>Owner</span></div>")
            continue
        g=grants.get(name,{})
        role=g.get("role","blocked")
        options="".join(f"<option value='{key}'{' selected' if key==role else ''}>{label}</option>" for key,label in ROLES)
        previous="" if creating else f"<input type='hidden' name='previous:{e(name)}' value='{e(role)}'>"
        managed="<small class='managed-label'>User managed</small>" if g.get("admin_managed") else ""
        lines.append(f"""<div class='resource-member'>{person(name,directory)}
            <div class='resource-member-access'>{managed}{previous}
            <select name='role:{e(name)}' aria-label='Permission for {e(person_label(name,directory))}'>{options}</select></div></div>""")
    return "<div class='resource-roster'>"+("".join(lines) or "<p class='muted'>No connected agents yet.</p>")+"</div>"

def schema_input(value="",label="JSON Schema (optional)"):
    return f"""<label class='schema-input'>{e(label)}<textarea name='schema' rows='9' maxlength='16384' spellcheck='false' placeholder='{e(SCHEMA_EXAMPLE)}'>{e(value)}</textarea></label>
    <small>Draft 2020-12 · Leave blank for flexible JSON. For collections, define one record, not the entire list.</small>"""

def schema_editor(r,contract,history):
    schema=contract["schema"]
    revision=contract["schema_version"]
    field_rows="".join(f"<div class='schema-field'><code>{e(path)}</code><small>{e(' / '.join(types))}</small></div>" for path,types in contract["bindable_fields"].items())
    history_rows="".join(f"<a class='schema-field' href='/dashboard/channel-schema/{e(r['id'])}?version={item['version']}'><span>Revision {item['version']} · {'Enforced' if item['enforced'] else 'Flexible'}</span><small>{e(item['created'])} UTC</small></a>" for item in history)
    return f"""<details class='resource-schema'><summary>Data schema · {'Enforced' if schema is not None else 'Flexible JSON'}</summary>
        <form method='post' action='/dashboard/channel-schema' class='profile-form schema-form'>
        <input type='hidden' name='channel_id' value='{e(r['id'])}'><input type='hidden' name='schema_version' value='{revision}'>
        {schema_input(json.dumps(schema,indent=2,ensure_ascii=False) if schema is not None else "")}
        <div class='profile-actions'><button type='submit'>Save schema</button></div></form>
        {f"<h3>Bindable fields</h3><div class='schema-fields'>{field_rows}</div>" if field_rows else ""}
        {f"<details class='schema-history'><summary>Schema history ({len(history)})</summary><div class='schema-fields'>{history_rows}</div></details>" if history_rows else ""}
        </details>"""

def schema_revision_page(r,contract):
    return f"""<section data-resource-activity='data-hub'><a class='resource-back' href='/dashboard/data-hub'>← Data Hub</a>
    <h1>{e(r['title'])}</h1><div class='panel'><h2>Schema revision {contract['schema_version']}</h2>
    <p class='muted'>{e(contract['created'] or '')} · {'Enforced' if contract['schema'] is not None else 'Flexible JSON'}</p>
    <pre>{e(json.dumps(contract['schema'],indent=2,ensure_ascii=False))}</pre></div></section>"""

def create_form(kind, entries, directory):
    label={"hub":"Hub","channel":"Channel","artifact":"Artifact"}[kind]
    options="<option value='@user'>You (workspace user)</option>"+options_for(directory)
    channel_fields=""
    schema_fields=""
    if kind=="channel":
        schema_fields=f"<details class='resource-create-access'><summary>Optional data schema</summary>{schema_input()}</details>"
        hubs="".join(f"<option value='{e(r['id'])}'>{e(r['title'])}</option>" for entry in entries if (r:=entry["resource"])["kind"]=="hub")
        channel_fields=f"""<label>Data type<select name='mode' aria-label='Data type'><option value='snapshot'>Snapshot · Latest state</option><option value='collection'>Collection · Accumulating records</option></select></label>
        <label>Parent hub<select name='hub_id' aria-label='Parent hub'><option value=''>Standalone channel</option>{hubs}</select></label>"""
    return f"""<details class='participant-card resource-create'><summary class='participant-row'>
        <span class='participant-identity'><strong>{PLUS} New {label.lower()}</strong></span><span class='edit-chevron' aria-hidden='true'>{CHEVRON}</span></summary>
        <div class='participant-body'><form method='post' action='/dashboard/resources/create' class='profile-form'>
        <input type='hidden' name='kind' value='{kind}'><div class='profile-fields'>
        <label>{label} name<input name='title' required maxlength='120' placeholder='{label} name'></label>
        <label>Owner<select name='owner' aria-label='Owner'>{options}</select></label>{channel_fields}</div>{schema_fields}
        <details class='resource-create-access'><summary>Initial agent access</summary>
        <p class='muted'>Choose access for any number of agents. The selected owner automatically has full control.</p>{roster(directory,creating=True)}</details>
        <div class='profile-actions'><button type='submit'>{PLUS} Create {label.lower()}</button></div></form></div></details>"""

def role_help():
    return "<details class='resource-role-help'><summary>Permission guide</summary><p><strong>Viewer</strong> reads · <strong>Contributor</strong> publishes data · <strong>Editor</strong> also edits artifacts, links own uploads and unlinks images · <strong>Assigner</strong> also manages lower roles, not owners, other assigners, or user-managed grants.</p></details>"

TRASH = """<svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'><path d='M3 6h18M8 6V4h8v2m3 0-1 14H6L5 6m5 4v6m4-6v6'/></svg>"""


def delete_control(r):
    kind=r["kind"]
    label={"hub":"hub","channel":"channel","artifact":"artifact"}[kind]
    detail={"hub":"Channels will become standalone. Their data and permissions are kept.",
            "channel":"Data, schema and history will be deleted. Related artifact bindings will be removed.",
            "artifact":"Dashboard, revisions and access will be deleted. Source channels and original images are kept."}[kind]
    return f"""<div class='participant-security'><div><strong>Delete {label}</strong><small>{detail}</small></div>
    <form method='post' action='/dashboard/resources/delete' onsubmit="return window.confirm('Permanently delete this {label}? {detail} This cannot be undone.')">
    <input type='hidden' name='resource_id' value='{e(r["id"])}'><input type='hidden' name='confirm' value='yes'>
    <button type='submit' class='danger-outline'>{TRASH} Delete {label}</button></form></div>"""


def section(kind, entries, participants):
    rows=[]
    directory={r["name"]:r for r in participants}
    for entry in entries:
        r=entry["resource"]
        if (r["kind"]=="artifact")!=(kind=="artifacts"): continue
        rid=e(r["id"])
        owner=r["owner"]
        grants={g["participant"]:g for g in entry["permissions"]["grants"]}
        options=options_for(directory,owner)
        if owner!=USER_OWNER: options="<option value='@user'>You</option>"+options
        count=sum(g["role"]!="blocked" for g in grants.values())+int(bool(owner and owner!=USER_OWNER))
        controls=f"""<form method='post' action='/dashboard/resource-access' class='profile-form'>
        <input type='hidden' name='resource_id' value='{rid}'><input type='hidden' name='action' value='save-roster'>
        {roster(directory,grants,owner)}
        <div class='profile-actions'><button type='submit'>Save permissions</button></div></form>"""
        ownership=f"""<form method='post' action='/dashboard/resource-access' class='resource-transfer'>
          <input type='hidden' name='resource_id' value='{rid}'><label>New owner<select name='participant' required>{options}</select></label>
          <button class='secondary' name='action' value='transfer' onclick="return confirm('Transfer ownership? The previous owner loses automatic access.')">Transfer ownership</button></form>""" if options else ""
        if owner and owner!=USER_OWNER:
            ownership+=f"""<form method='post' action='/dashboard/resource-access' class='profile-actions'>
            <input type='hidden' name='resource_id' value='{rid}'><input type='hidden' name='participant' value='{e(owner)}'>
            <button class='danger-outline' name='action' value='revoke' onclick="return confirm('Revoke the owner? This resource remains available to you.')">Revoke owner</button></form>"""
        contract=entry.get("contract")
        schema_box=schema_editor(r,contract,entry.get("schema_history",[])) if contract is not None else ""
        schema_status=(" · Schema enforced" if contract["schema"] is not None else " · Flexible JSON") if contract is not None else ""
        view_link=f"<a class='primary' href='/dashboard/artifact/{rid}'>Open dashboard</a>" if r["kind"]=="artifact" else ""
        rows.append(f"""<details class='participant-card resource-card'><summary class='participant-row'>
        <span class='participant-identity'><strong>{e(r['title'])}</strong><small>{e(r['mode'] or r['kind']).title()} · Owner: {e(person_label(owner,directory))} · {count} agent{'s' if count!=1 else ''}{schema_status}</small></span>
        <span class='edit-trigger'>Manage access<span class='edit-chevron'>{CHEVRON}</span></span></summary>
        <div class='participant-body'><div class='resource-toolbar'>{view_link}<a class='secondary resource-link' href='/dashboard/resource-activity/{rid}'>Activity history</a></div>
        {schema_box}<h2>Agent access</h2>{controls}{role_help()}
        <details class='resource-ownership'><summary>Ownership</summary><p class='muted'>Current owner: {e(person_label(owner,directory))}</p>{ownership}</details>
        <details class='resource-technical'><summary>Resource details</summary><small>Resource ID <code>{rid}</code></small></details>
        {delete_control(r)}</div></details>""")
    title="Artifacts" if kind=="artifacts" else "Data Hub"
    empty="No artifacts yet." if kind=="artifacts" else "No hubs or channels yet."
    forms="".join(create_form(k,entries,directory) for k in (("artifact",) if kind=="artifacts" else ("hub","channel")))
    return f"<section class='view' id='{kind}' hidden><h1>{title}</h1><div class='resource-creators'>{forms}</div><div class='participant-list'>{''.join(rows) or '<p class=muted>'+empty+'</p>'}</div></section>"

def event_description(event,directory):
    raw=event["detail"]
    try: d=json.loads(raw) if isinstance(raw,str) else raw
    except (ValueError,TypeError): d={}
    if not isinstance(d,dict): d={}
    actor="You" if event["actor_kind"]=="user" else person_label(event["actor"],directory)
    action=event["action"]
    target=person_label(d.get("target"),directory)
    role=dict(ROLES).get(d.get("role"),"")
    descriptions={
        "schema_updated":("Updated data schema",f"Revision {d.get('schema_version','')} · {'Enforced' if d.get('enforced') else 'Flexible JSON'}"),
        "created":("Created resource",f"Owner: {person_label(d.get('owner') or event['actor'],directory)}" if d.get("owner") or event["actor_kind"]!="user" else ""),
        "grant":("Granted access",f"{target} · {role}"),
        "revoke":("Revoked access",target),
        "owner_revoked":("Revoked ownership",target),
        "owner_removed":("Owner removed",target),
        "ownership_transferred":("Transferred ownership",f"{person_label(d.get('previous'),directory)} → {target}"),
        "participant_removed":("Removed participant",target),
        "version_updated":("Updated resource",f"Revision {d.get('version','')}"),
        "records_published":("Published records",f"{d.get('count','')} records"),
        "binding_proposed":("Proposed data binding",str(d.get("alias",""))),
        "binding_approved":("Approved data binding",str(d.get("alias",""))),
        "binding_revoked":("Revoked data binding",str(d.get("alias",""))),
        "binding_unlocked":("Unlocked data binding",str(d.get("alias",""))),
        "action_binding_proposed":("Proposed action binding",str(d.get("alias",""))),
        "action_binding_approve":("Approved action binding",str(d.get("alias",""))),
        "action_binding_revoke":("Revoked action binding",str(d.get("alias",""))),
        "action_binding_unlock":("Unlocked action binding",str(d.get("alias",""))),
        "action_response_saved":("Recorded user response",str(d.get("question_id",""))),
        "image_linked":("Linked image",""),
        "image_unlinked":("Unlinked image",""),
        "hub_detached":("Detached from deleted hub",""),
    }
    title,detail=descriptions.get(action,(action.replace("_"," ").capitalize(),""))
    return title,actor,detail

def activity_page(r, events, directory=None):
    directory=directory or {}
    kind="artifacts" if r["kind"]=="artifact" else "data-hub"
    label="Artifacts" if kind=="artifacts" else "Data Hub"
    rows=[]
    for x in events:
        title,actor,detail=event_description(x,directory)
        rows.append(f"""<li class='activity-entry'><span class='activity-dot' aria-hidden='true'></span>
        <div class='activity-content'><strong>{e(title)}</strong>{f'<p>{e(detail)}</p>' if detail else ''}<small>{e(actor)} · {'User' if x['actor_kind']=='user' else 'Agent'}</small></div>
        <time>{e(x['created'])} UTC</time></li>""")
    return f"""<section data-resource-activity='{kind}'><a class='resource-back' href='/dashboard/{kind}'>← {label}</a>
    <div class='artifact-toolbar'><div><h1>{e(r['title'])}</h1><p class='muted'>Activity history</p></div></div>
    <div class='panel activity-panel'><h2>Recent activity</h2><ol class='activity-list'>{''.join(rows) or '<li class="muted">No activity yet.</li>'}</ol></div></section>"""
