from fastapi.responses import Response
from urllib.parse import quote
from ..web import views as frontend
from ..web import resources as resource_views
from ..resources import service as resources, contracts
from contextlib import closing
from . import oauth as mcp_oauth
from urllib.parse import urlencode
import os, secrets, hashlib, hmac, time, html, re
from urllib.parse import parse_qs, urlsplit
from fastapi import Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from authlib.integrations.starlette_client import OAuth
from starlette.middleware.sessions import SessionMiddleware

page = frontend.page

def enabled(name, default="false"):
    return os.getenv(name, default).lower() == "true"

from .security import digest

def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()

def install(app, run, db):
    local = enabled("AUTH_LOCAL_ENABLED", "true")
    oidc = enabled("AUTH_OIDC_ENABLED")
    public = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
    secure = public.startswith("https://")
    secret = os.getenv("SESSION_SECRET", "")
    if oidc and len(secret) < 32:
        raise RuntimeError("OIDC requires SESSION_SECRET of at least 32 characters")
    app.add_middleware(SessionMiddleware, secret_key=secret or secrets.token_hex(32), session_cookie="bridge_oidc", https_only=secure, same_site="lax", max_age=600)
    oauth = OAuth()
    if oidc:
        oauth.register("provider", client_id=os.environ["OIDC_CLIENT_ID"], client_secret=os.environ["OIDC_CLIENT_SECRET"], server_metadata_url=os.environ["OIDC_ISSUER_URL"].rstrip("/")+"/.well-known/openid-configuration", client_kwargs={"scope":"openid profile email", "code_challenge_method":"S256"})
    def initialize(c):
        c.execute("CREATE TABLE IF NOT EXISTS users (id text PRIMARY KEY, email text NOT NULL, salt text, password text, issuer text, subject text, UNIQUE(issuer,subject))")
        c.execute("CREATE TABLE IF NOT EXISTS sessions (token text PRIMARY KEY, user_id text NOT NULL, expires integer NOT NULL)")
        email=os.getenv("ADMIN_EMAIL","").strip().lower()
        password=os.getenv("ADMIN_PASSWORD","")
        if local and email and password:
            if len(password)<12: raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters")
            salt=secrets.token_hex(16)
            c.execute("INSERT OR IGNORE INTO users(id,email,salt,password) VALUES (?,?,?,?)",("local-admin",email,salt,password_hash(password,salt)))
    def current(request):
        token=request.cookies.get("bridge_session","")
        return run("SELECT users.id,users.email FROM sessions JOIN users ON users.id=sessions.user_id WHERE token=? AND expires>?",(digest(token),int(time.time())),True)
    def session(user, request):
        token=secrets.token_urlsafe(32)
        run("INSERT INTO sessions(token,user_id,expires) VALUES (?,?,?)",(digest(token),user,int(time.time())+86400*7))
        pending=request.session.pop("oauth_pending",None)
        response=RedirectResponse("/oauth/authorize?"+urlencode(pending) if pending else "/dashboard",303)
        response.set_cookie("bridge_session",token,httponly=True,secure=secure,samesite="lax",max_age=86400*7)
        return response
    def origin(request):
        expected=urlsplit(public)
        if request.headers.get("origin") != expected.scheme+"://"+expected.netloc:
            raise HTTPException(403,"Invalid origin")
    @app.get("/",response_class=HTMLResponse)
    @app.get("/login",response_class=HTMLResponse)
    def login(request:Request):
        if current(request): return RedirectResponse("/dashboard",303)
        form='<form method="post" action="/login"><input name="email" type="email" required placeholder="Email"><input name="password" type="password" required placeholder="Password"><button>Sign in</button></form>' if local else ""
        link='<a href="/auth/oidc">Sign in with identity provider</a>' if oidc else ""
        return page("<h1>Welcome back</h1><p>Sign in to your private communication workspace.</p>"+form+link.replace("<a ","<a class='primary' "))
    @app.post("/login")
    async def login_post(request:Request):
        origin(request)
        if not local: raise HTTPException(404)
        data=parse_qs((await request.body()).decode())
        email=data.get("email",[""])[0].lower()
        password=data.get("password",[""])[0]
        user=run("SELECT * FROM users WHERE id='local-admin' AND email=?",(email,),True)
        if len(password)>1024 or not user or not hmac.compare_digest(password_hash(password,user["salt"]),user["password"]):
            raise HTTPException(401,"Invalid credentials")
        return session(user["id"],request)
    @app.get("/auth/oidc")
    async def oidc_start(request:Request):
        if not oidc: raise HTTPException(404)
        return await oauth.provider.authorize_redirect(request,public+"/auth/callback")
    @app.get("/auth/callback")
    async def oidc_callback(request:Request):
        if not oidc: raise HTTPException(404)
        token=await oauth.provider.authorize_access_token(request)
        info=token.get("userinfo")
        allowed={s.strip() for s in os.getenv("OIDC_ALLOWED_SUBJECT","").split(",") if s.strip()}
        if not info or not info.get("iss") or not info.get("sub"):
            raise HTTPException(403,"Missing validated OIDC identity")
        if allowed and info["sub"] not in allowed:
            raise HTTPException(403,"OIDC subject not authorized")
        issuer=info["iss"]
        subject=info["sub"]
        uid="oidc-"+digest(issuer+"|"+subject)
        run("INSERT OR IGNORE INTO users(id,email,issuer,subject) VALUES (?,?,?,?)",(uid,info.get("email",""),issuer,subject))
        return session(uid,request)
    @app.get("/dashboard",response_class=HTMLResponse)
    @app.get("/dashboard/{tab}",response_class=HTMLResponse)
    def dashboard(request:Request, tab: str = "overview"):
        if tab not in ("overview","correspondence","participants","data-hub","artifacts","settings"): raise HTTPException(404)
        user=current(request)
        if not user: return RedirectResponse("/login",303)
        rows=run("SELECT name, provider, display_name, (token_hash IS NOT NULL OR EXISTS (SELECT 1 FROM oauth_tokens WHERE owner=participants.owner AND participant=participants.name AND expires>unixepoch()) OR EXISTS (SELECT 1 FROM oauth_refresh WHERE owner=participants.owner AND participant=participants.name AND expires>unixepoch())) AS active FROM participants WHERE owner=? ORDER BY name",(user["id"],))
        requests=run("SELECT * FROM requests WHERE workspace=? ORDER BY created DESC LIMIT 100",(user["id"],))
        e=html.escape
        for row in requests:
            row['attachments']=run('SELECT a.id,a.filename,a.mime_type,a.size,l.direction FROM attachments a JOIN request_attachments l ON a.id=l.attachment_id WHERE l.request_id=? AND a.workspace=?',(row['id'],user['id']))
        items=frontend.participant_items(rows)
        return frontend.dashboard(user,rows,requests,public,items,resources.admin_resources(user["id"]))

    @app.post("/dashboard/resources/create")
    async def create_resource(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        data=parse_qs((await request.body()).decode())
        def field(name,default=""): return data.get(name,[default])[0]
        kind=field("kind")
        try:
            resources.admin_create(user["id"],kind,field("title"),field("mode") or None,
                                   field("hub_id") or None,field("owner",resources.USER_OWNER),
                                   {k[5:]:v[0] for k,v in data.items() if k.startswith("role:")},
                                   schema=contracts.parse(field("schema")))
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        return RedirectResponse("/dashboard/artifacts" if kind=="artifact" else "/dashboard/data-hub",303)

    @app.post("/dashboard/channel-schema")
    async def save_channel_schema(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        data=parse_qs((await request.body()).decode())
        def field(name,default=""): return data.get(name,[default])[0]
        try:
            resources.admin_set_schema(user["id"],field("channel_id"),contracts.parse(field("schema")),int(field("schema_version")))
        except ValueError as exc:
            return page("<section data-resource-activity='data-hub'><a class='resource-back' href='/dashboard/data-hub'>← Data Hub</a><div class='panel'><h1>Schema not saved</h1><p role='alert'>"+html.escape(str(exc))+"</p><p>Go back to revise the schema, or reload to get the latest revision.</p></div></section>",dashboard=True,status_code=400)
        return RedirectResponse("/dashboard/data-hub",303)

    @app.get("/dashboard/channel-schema/{rid}",response_class=HTMLResponse)
    def channel_schema_revision(request:Request,rid:str,version:int|None=None):
        user=current(request)
        if not user: raise HTTPException(401)
        with resources.transaction() as c:
            try:
                row=resources.resource(c,user["id"],rid)
                if row["kind"]!="channel": raise ValueError("Not a channel")
                contract=contracts.current(c,rid,version)
            except ValueError as exc: raise HTTPException(404,"Schema revision not available") from exc
        return page(resource_views.schema_revision_page(row,contract),dashboard=True,headers={"Cache-Control":"no-store"})

    @app.post("/dashboard/resource-access")
    async def manage_resource_access(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        data=parse_qs((await request.body()).decode())
        try:
            if data.get("action",[""])[0]=="save-roster":
                result=resources.admin_update_roster(user["id"],data.get("resource_id",[""])[0],
                    {k[5:]:v[0] for k,v in data.items() if k.startswith("role:")},
                    {k[9:]:v[0] for k,v in data.items() if k.startswith("previous:")})
            else:
                result=resources.admin_change(user["id"],data.get("resource_id",[""])[0],
                    data.get("participant",[""])[0],data.get("action",[""])[0],data.get("role",[""])[0])
        except ValueError as exc:
            raise HTTPException(400,str(exc)) from exc
        row=run("SELECT kind FROM shared_resources WHERE workspace=? AND id=?",(user["id"],result["resource_id"]),True)
        return RedirectResponse("/dashboard/artifacts" if row["kind"]=="artifact" else "/dashboard/data-hub",303)

    @app.post("/dashboard/resources/delete")
    async def delete_resource(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        form=parse_qs((await request.body()).decode())
        if form.get("confirm",[""])[0]!="yes": raise HTTPException(400,"Explicit deletion confirmation required")
        try:
            result=resources.admin_delete(user["id"],form.get("resource_id",[""])[0])
        except ValueError as exc: raise HTTPException(404,"Resource not found or not accessible") from exc
        return RedirectResponse("/dashboard/artifacts" if result["kind"]=="artifact" else "/dashboard/data-hub",303)

    @app.get("/dashboard/resource-activity/{rid}")
    def resource_activity(request:Request,rid:str):
        user=current(request)
        if not user: raise HTTPException(401)
        with resources.transaction() as c:
            try: row=resources.resource(c,user["id"],rid)
            except ValueError as exc: raise HTTPException(404,"Resource not available") from exc
            events=[dict(x) for x in c.execute("SELECT * FROM shared_activity WHERE resource_id=? ORDER BY seq DESC LIMIT 50",(rid,))]
            directory={p["name"]:dict(p) for p in c.execute("SELECT name,display_name,provider FROM participants WHERE owner=?",(user["id"],))}
        return page(resource_views.activity_page(row,events,directory),dashboard=True,headers={"Cache-Control":"no-store"})

    from ..artifacts.web import install as install_artifacts
    install_artifacts(app,current,origin,page)

    @app.get("/dashboard/upload/{token}")
    def upload_page(request:Request,token:str):
        user=current(request)
        if not user: return page("<h1>Sign in required</h1><p>Sign in to Tayori in another tab, then reopen this link.</p><a href='/login' target='_blank' rel='noopener'>Sign in</a>")
        row=run("SELECT uploader FROM attachment_uploads WHERE token=? AND workspace=? AND expires>unixepoch()",(digest(token),user["id"]),True)
        if not row: raise HTTPException(404,"Upload link expired or unavailable")
        return page("<h1>Upload attachment</h1><p>Upload the original file for "+html.escape(row["uploader"])+".</p><input id='file' type='file'><button id='send'>Upload</button><pre id='result'></pre><script>document.getElementById('send').onclick=async()=>{const f=document.getElementById('file').files[0];if(!f)return;const r=await fetch(location.pathname+'?filename='+encodeURIComponent(f.name),{method:'POST',headers:{'Content-Type':f.type||'application/octet-stream'},body:f});const d=await r.json();document.getElementById('result').textContent=r.ok?'Copy this attachment ID back to your assistant: '+d.id:JSON.stringify(d);};</script>",headers={"Referrer-Policy":"no-referrer","Cache-Control":"no-store"})

    @app.post("/dashboard/upload/{token}")
    async def upload_file(request:Request,token:str,filename:str):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        limit=int(os.getenv("MAX_ATTACHMENT_BYTES","10485760"))
        quota=int(os.getenv("MAX_WORKSPACE_ATTACHMENT_BYTES","104857600"))
        mime=request.headers.get("content-type","application/octet-stream").lower()
        if not filename or len(filename)>200 or any(ord(x)<32 or x in "/\\" for x in filename) or filename in (".",".."): raise HTTPException(400,"Invalid filename")
        if len(mime)>120 or not re.fullmatch(r"[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+",mime): raise HTTPException(400,"Invalid MIME type")
        key=digest(token)
        if not run("SELECT uploader FROM attachment_uploads WHERE token=? AND workspace=? AND expires>unixepoch()",(key,user["id"]),True): raise HTTPException(404)
        data=bytearray()
        async for chunk in request.stream():
            if len(data)+len(chunk)>limit: raise HTTPException(413)
            data.extend(chunk)
        if not data: raise HTTPException(400,"Empty file")
        import uuid
        aid=str(uuid.uuid4())
        with closing(db()) as c,c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("DELETE FROM attachment_uploads WHERE token=? AND workspace=? AND expires>unixepoch() RETURNING uploader",(key,user["id"])).fetchone()
            if not row: raise HTTPException(404)
            used=c.execute("SELECT coalesce(sum(size),0) FROM attachments WHERE workspace=?",(user["id"],)).fetchone()[0]
            if used+len(data)>quota: raise HTTPException(413,"Workspace quota exceeded")
            c.execute("INSERT INTO attachments(id,workspace,uploader,filename,mime_type,size,sha256,data) VALUES (?,?,?,?,?,?,?,?)",(aid,user["id"],row["uploader"],filename,mime,len(data),hashlib.sha256(data).hexdigest(),bytes(data)))
        return {"id":aid,"filename":filename,"size":len(data)}

    @app.get("/dashboard/attachments/{attachment_id}")
    def download_attachment(request:Request, attachment_id:str):
        user=current(request)
        if not user: raise HTTPException(401)
        with closing(db()) as c:
            row=c.execute("SELECT * FROM attachments WHERE id=? AND workspace=?",(attachment_id,user["id"])).fetchone()
            if not row: raise HTTPException(404)
            return Response(row["data"],media_type="application/octet-stream",headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(row["filename"],safe=""),"X-Content-Type-Options":"nosniff","Cache-Control":"no-store"})
    @app.post("/dashboard/correspondence/delete")
    async def delete_correspondence(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        data=parse_qs((await request.body()).decode())
        request_id=data.get("id",[""])[0]
        if not request_id or len(request_id)>128: raise HTTPException(400,"Invalid request ID")
        with closing(db()) as c,c:
            deleted=c.execute("DELETE FROM requests WHERE id=? AND workspace=?",(request_id,user["id"]))
            if deleted.rowcount!=1: raise HTTPException(404,"Correspondence not found")
            ids=[r[0] for r in c.execute("SELECT attachment_id FROM request_attachments WHERE request_id=?",(request_id,))]
            c.execute("DELETE FROM request_attachments WHERE request_id=?",(request_id,))
            for aid in ids:
                c.execute("DELETE FROM attachments WHERE id=? AND workspace=? AND NOT EXISTS(SELECT 1 FROM request_attachments WHERE attachment_id=attachments.id) AND NOT EXISTS(SELECT 1 FROM artifact_images WHERE attachment_id=attachments.id)",(aid,user["id"]))
        return RedirectResponse("/dashboard/correspondence",303)
    @app.post("/dashboard/participants")
    async def manage_participant(request:Request):
        origin(request)
        user=current(request)
        if not user: raise HTTPException(401)
        data=parse_qs((await request.body()).decode())
        name=data.get("name",[""])[0]
        action=data.get("action",[""])[0]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",name): raise HTTPException(400,"Invalid participant name")
        if action=="edit":
            provider=data.get("provider",["other"])[0]
            display=data.get("display_name",[""])[0].strip()
            if provider not in frontend.PROVIDERS or len(display)>80: raise HTTPException(400,"Invalid participant metadata")
            run("UPDATE participants SET provider=?,display_name=? WHERE owner=? AND name=?",(provider,display or None,user["id"],name))
            return RedirectResponse("/dashboard/participants",303)
        if action in ("revoke","remove"):
            with closing(db()) as c,c:
                c.execute("UPDATE participants SET token_hash=NULL WHERE owner=? AND name=?",(user["id"],name))
                for table in ("oauth_tokens","oauth_refresh","oauth_codes"):
                    c.execute("DELETE FROM "+table+" WHERE owner=? AND participant=?",(user["id"],name))
                c.execute("DELETE FROM binary_upload_grants WHERE workspace=? AND participant=?",(user["id"],name))
                if action=="remove":
                    resources.remove_participant(c,user["id"],name)
                    c.execute("DELETE FROM participants WHERE owner=? AND name=?",(user["id"],name))
            return RedirectResponse("/dashboard",303)
        if action!="issue": raise HTTPException(400)
        token=secrets.token_urlsafe(32)
        run("INSERT INTO participants(owner,name,token_hash) VALUES (?,?,?) ON CONFLICT(owner,name) DO UPDATE SET token_hash=excluded.token_hash",(user["id"],name,digest(token)))
        return page("<h1>Participant token</h1><p>Copy now; this token will not be displayed again.</p><pre>"+html.escape(token)+"</pre><a href='/dashboard'>Back</a>",headers={"Cache-Control":"no-store","Referrer-Policy":"no-referrer"})
    @app.post("/logout")
    def logout(request:Request):
        origin(request)
        run("DELETE FROM sessions WHERE token=?",(digest(request.cookies.get("bridge_session","")),))
        response=RedirectResponse("/login",303)
        response.delete_cookie("bridge_session")
        return response
    init_oauth=mcp_oauth.install(app,run,db,current,origin)
    def initialize_all(c):
        initialize(c)
        init_oauth(c)
    return initialize_all
