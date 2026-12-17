"""Resource administration in the existing Tayori dashboard shell."""
import html
from ..resources.service import USER_OWNER

def e(value):
    return html.escape(str(value if value is not None else ""),quote=True)

PLUS = """<svg class='action-icon' width='16' height='16' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.7' stroke-linecap='round' aria-hidden='true'><path d='M12 5v14M5 12h14'/></svg>"""


def create_form(kind, entries, names):
    label={"hub":"Hub","channel":"Channel","artifact":"Artifact"}[kind]
    options="<option value='@user'>You (workspace user)</option>"+"".join(
        f"<option value='{e(name)}'>{e(display)} ({e(name)})</option>" for name,display in names.items())
    channel_fields=""
    if kind=="channel":
        hubs="".join(f"<option value='{e(r['id'])}'>{e(r['title'])}</option>" for entry in entries if (r:=entry["resource"])["kind"]=="hub")
        channel_fields=f"""<label>Data type<select name='mode'><option value='snapshot'>Snapshot · Latest state</option><option value='collection'>Collection · Accumulating records</option></select></label>
        <label>Parent hub<select name='hub_id'><option value=''>Standalone channel</option>{hubs}</select></label>"""
    return f"""<details class='participant-card resource-create'><summary class='participant-row'>
        <span class='participant-identity'><strong>{PLUS} New {label.lower()}</strong></span><span class='edit-chevron' aria-hidden='true'>⌄</span></summary>
        <div class='participant-body'><form method='post' action='/dashboard/resources/create' class='profile-form'>
        <input type='hidden' name='kind' value='{kind}'><div class='profile-fields'>
        <label>{label} name<input name='title' required maxlength='120' placeholder='{label} name'></label>
        <label>Owner<select name='owner'>{options}</select></label>{channel_fields}</div>
        <div class='profile-actions'><button type='submit'>{PLUS} Create {label.lower()}</button></div></form></div></details>"""


def section(kind, entries, participants):
    rows=[]
    names={r["name"]:r["display_name"] or r["name"] for r in participants}
    for entry in entries:
        r=entry["resource"]
        if (r["kind"]=="artifact")!=(kind=="artifacts"):
            continue
        rid=e(r["id"])
        owner=r["owner"]
        owner_label="You" if owner==USER_OWNER else names.get(owner,owner) if owner else "Unassigned · transfer ownership to recover"
        grants={g["participant"]:g for g in entry["permissions"]["grants"]}
        options="".join(f"<option value='{e(name)}'>{e(label)} ({e(name)})</option>" for name,label in names.items() if name!=owner)
        grant_rows=[]
        for name,g in grants.items():
            grant_rows.append(f"<div class='agent'><strong>{e(names.get(name,name))}</strong><small>{e('Revoked' if g['role']=='blocked' else g['role'].title())}{' · User managed' if g['admin_managed'] else ''}</small></div>")
        controls=f"""<form method='post' action='/dashboard/resource-access' class='profile-form'>
        <input type='hidden' name='resource_id' value='{rid}'>
        <div class='profile-fields'><label>Participant<select name='participant' required>{options}</select></label>
        <label>Permission<select name='role'><option value='viewer'>Viewer · Read</option><option value='contributor'>Contributor · Publish data</option><option value='editor'>Editor · Edit source</option></select></label></div>
        <div class='profile-actions resource-actions'><button class='secondary' name='action' value='transfer' onclick="return confirm('Transfer ownership to this participant?')">Transfer ownership</button><button class='danger-outline' name='action' value='revoke'>Revoke access</button><button name='action' value='grant'>Save access</button></div></form>""" if options else "<p class='muted'>No other registered participants.</p>"
        if owner and owner!=USER_OWNER:
            controls+=f"""<form method='post' action='/dashboard/resource-access' class='profile-actions'>
            <input type='hidden' name='resource_id' value='{rid}'><input type='hidden' name='participant' value='{e(owner)}'>
            <button class='danger-outline' name='action' value='revoke' onclick="return confirm('Revoke the owner? This resource will remain available to you and existing collaborators.')">Revoke owner</button></form>"""
        if owner!=USER_OWNER:
            controls+=f"""<form method='post' action='/dashboard/resource-access' class='profile-actions'>
            <input type='hidden' name='resource_id' value='{rid}'><input type='hidden' name='participant' value='@user'>
            <button class='secondary' name='action' value='transfer' onclick="return confirm('Take ownership of this resource? The previous owner loses automatic access.')">Take ownership</button></form>"""
        view_link=f"<a class='primary' href='/dashboard/artifact/{rid}'>Open dashboard</a>" if r["kind"]=="artifact" else ""
        rows.append(f"""<details class='participant-card'><summary class='participant-row'>
        <span class='participant-identity'><strong>{e(r['title'])}</strong><small>{e(r['mode'] or r['kind']).title()} · Owner: {e(owner_label)}</small></span>
        <span class='edit-trigger'>Manage access</span></summary>
        <div class='participant-body'>{view_link}<small>Resource ID: <code>{rid}</code></small>
        <h2>Permissions</h2>{''.join(grant_rows) or "<p class='muted'>Private to owner and user.</p>"}
        {controls}<details><summary>Activity</summary><a href='/dashboard/resource-activity/{rid}'>View permission and revision history</a></details></div></details>""")
    title="Artifacts" if kind=="artifacts" else "Data Hub"
    empty="No artifacts yet. Create one or ask a connected agent." if kind=="artifacts" else "No hubs or channels yet. Create one or ask a connected agent."
    forms="".join(create_form(k,entries,names) for k in (("artifact",) if kind=="artifacts" else ("hub","channel")))
    return f"<section class='view' id='{kind}' hidden><h1>{title}</h1><div class='resource-creators'>{forms}</div><div class='participant-list'>{''.join(rows) or '<p class=muted>'+empty+'</p>'}</div></section>"

def activity_page(r, events):
    rows="".join(f"<div class='agent'><strong>{e(x['action'].replace('_',' ').title())}</strong><small>{e(x['actor_kind'])} · {e(x['actor'])} · {e(x['created'])}</small><code>{e(x['detail'])}</code></div>" for x in events)
    return f"<h1>{e(r['title'])}</h1><h2>Recent activity</h2>{rows or '<p>No activity.</p>'}<a href='/dashboard/{'artifacts' if r['kind']=='artifact' else 'data-hub'}'>Back to resources</a>"
