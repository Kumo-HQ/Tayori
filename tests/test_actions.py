"""Action bindings: consent, exact question matching, browser-only responses."""
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as r
from tayori.artifacts import actions as a, web
from tayori.web.views import page

class Actions(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp.name,"test.db")})
        env.start(); self.addCleanup(env.stop)
        initialize_database(lambda c:None); initialize_database(lambda c:None)
        for scope in ("alice","bob"):
            for name in ("owner","input","output","editor"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",(scope,name))
        self.addCleanup(workspace.reset,workspace.set("alice"))
        self.addCleanup(identity.reset,identity.set("owner"))
        self.art=r.create_artifact("Questions")["id"]
        self.ch=r.create_channel("Input")["id"]
        self.question={"question_id":"q-1","question":"Proceed?","options":["Yes","No"]}
        r.publish_channel(self.ch,self.question,0)
        r.update_artifact(self.art,'<div data-tayori-action="poll"></div>',0)
    def bind(self,**kwargs):
        return a.bind_artifact_action(self.art,"poll",self.ch,**kwargs)
    def submit(self,b,**kwargs):
        return a.submit("alice",self.art,"poll",**({"action_revision":b["revision"],"artifact_revision":1,"question_id":"q-1","question_revision":1,"answer":"Yes"}|kwargs))
    def test_auto_hub_and_exact_matching(self):
        b=self.bind()
        self.assertEqual(b["status"],"approved")
        self.assertNotEqual(b["output_channel_id"],self.ch)
        schema=r.get_channel_schema(b["output_channel_id"])["schema"]
        self.assertEqual(schema,a.RESPONSE_SCHEMA)
        self.assertIsNotNone(b["output_hub_id"])
        state,tag=web.state("alice",self.art,1)
        self.assertEqual(state["actions"]["poll"]["questions"][0]["question_id"],"q-1")
        for mismatch in ({"question_id":"q-2"},{"question_revision":2},{"answer":"Maybe"},{"artifact_revision":0},{"action_revision":2}):
            with self.assertRaises(ValueError): self.submit(b,**mismatch)
        result=self.submit(b)
        self.assertEqual(self.submit(b),{"response_id":result["response_id"],"replayed":True})
        with self.assertRaisesRegex(ValueError,"already answered"): self.submit(b,answer="No")
        records=r.list_channel_records(b["output_channel_id"])["records"]
        self.assertEqual(len(records),1)
        self.assertEqual(records[0]["producer"],"@user")
        self.assertEqual(records[0]["value"]["question_channel_id"],self.ch)
        self.assertEqual(records[0]["value"]["answer"],"Yes")
        state,newtag=web.state("alice",self.art,1)
        self.assertNotEqual(tag,newtag)
        self.assertEqual(state["actions"]["poll"]["questions"][0]["answered"],"Yes")
        self.assertEqual(r.get_channel(self.ch)["revision"]["value"],self.question)
        r.publish_channel(self.ch,self.question|{"question":"Revised?"},1)
        with self.assertRaises(ValueError): self.submit(b)
        self.submit(b,question_revision=2,answer="No")
        self.assertEqual(len(r.list_channel_records(b["output_channel_id"])["records"]),2)
        with self.assertRaises(ValueError): a.submit("bob",self.art,"poll",1,1,"q-1",2,"No")
        r.delete_resource(self.art,True)
        self.assertEqual(len(r.list_channel_records(b["output_channel_id"])["records"]),2)
    def test_manual_destinations_and_dual_consent(self):
        hub=r.create_hub("Existing")["id"]
        b=self.bind(output_hub_id=hub)
        self.assertEqual(b["output_hub_id"],hub)
        identity.set("input")
        ch=r.create_channel("Other questions")["id"]
        r.publish_channel(ch,self.question,0); r.grant_access(ch,"owner","viewer")
        identity.set("output")
        out=r.create_channel("Existing response collection","collection")["id"]
        r.grant_access(out,"owner","viewer")
        identity.set("owner")
        b=a.bind_artifact_action(self.art,"poll",ch,output_channel_id=out,expected_revision=1)
        self.assertEqual(b["status"],"pending")
        with self.assertRaises(ValueError): self.submit(b)
        with self.assertRaises(ValueError): a.approve_artifact_action(self.art,"poll",2)
        r.grant_access(self.art,"editor","assigner"); identity.set("editor")
        with self.assertRaises(ValueError): a.bind_artifact_action(self.art,"poll",ch,output_channel_id=out,expected_revision=2)
        identity.set("input"); self.assertEqual(a.list_artifact_actions(channel_id=ch)[0]["status"],"pending")
        self.assertEqual(a.approve_artifact_action(self.art,"poll",2)["status"],"pending")
        identity.set("output"); b=a.approve_artifact_action(self.art,"poll",3)
        self.assertEqual(b["status"],"approved")
        self.submit(b)
        self.assertEqual(r.list_channel_records(out)["records"][0]["value"]["question_id"],"q-1")
        r.revoke_access(out,"owner")
        self.assertEqual(a.list_artifact_actions(channel_id=out)[0]["status"],"revoked")
        with self.assertRaises(ValueError): self.submit(b)
    def test_editor_shared_owner_can_enable_existing_and_create_new_actions(self):
        out=r.create_channel("Responses","collection",schema=a.RESPONSE_SCHEMA)["id"]
        # Reproduce a pending legacy proposal without altering its question or response records.
        b=self.bind(output_channel_id=out)
        run("UPDATE artifact_actions SET input_approved=0,output_approved=0 WHERE artifact_id=?",(self.art,))
        for rid in (self.art,self.ch,out): r.grant_access(rid,"editor","editor")
        identity.set("editor")
        self.assertEqual(a.list_artifact_actions(artifact_id=self.art)[0]["status"],"pending")
        self.assertEqual(web.state("alice",self.art,1)[0]["actions"]["poll"]["status"],"unavailable")
        with self.assertRaisesRegex(ValueError,"revision conflict"): a.approve_artifact_action(self.art,"poll",0)
        b=a.approve_artifact_action(self.art,"poll",1)
        self.assertEqual(b["status"],"approved")
        self.assertEqual(b["output_channel_id"],out)
        self.assertEqual(r.list_channel_records(out)["records"],[])
        self.assertEqual(web.state("alice",self.art,1)[0]["actions"]["poll"]["questions"][0]["options"],["Yes","No"])
        # Use the actual authenticated browser endpoint, not an agent submission.
        app=FastAPI()
        def origin(req):
            if req.headers.get("origin")!="http://testserver": raise HTTPException(403)
        web.install(app,lambda req:{"id":"alice"} if req.headers.get("x-session")=="yes" else None,origin,page)
        c=TestClient(app); url=f"/dashboard/artifact/{self.art}/action"
        payload={"alias":"poll","action_revision":b["revision"],"artifact_revision":1,"question_id":"q-1","question_revision":1,"answer":"Yes"}
        self.assertEqual(c.post(url,json=payload,headers={"origin":"http://testserver"}).status_code,401)
        self.assertEqual(c.post(url,json=payload,headers={"origin":"http://testserver","x-session":"yes"}).status_code,200)
        self.assertEqual(r.list_channel_records(out)["records"][0]["producer"],"@user")
        new=a.bind_artifact_action(self.art,"second",self.ch)
        self.assertEqual(new["status"],"approved")
        self.assertEqual(r.get_channel(new["output_channel_id"])["owner"],"owner")
        self.assertEqual(r.get_channel(new["output_channel_id"])["role"],"editor")
        self.assertEqual(r.get_channel_schema(new["output_channel_id"])["schema"],a.RESPONSE_SCHEMA)
        self.assertEqual(r.list_channel_records(new["output_channel_id"])["records"],[])
        identity.set("owner")
        self.assertEqual(r.get_channel(new["output_channel_id"])["role"],"owner")
        a.revoke_artifact_action(self.art,"poll",b["revision"])
        identity.set("editor")
        with self.assertRaises(ValueError): a.approve_artifact_action(self.art,"poll",b["revision"]+1)
        revoked_revision=b["revision"]+1
        # Explicitly re-propose the same previously delegated connection, not an
        # approval of the revoked revision itself.
        with self.assertRaises(ValueError): self.bind(expected_revision=revoked_revision)
        recovered=self.bind(output_channel_id=out,expected_revision=revoked_revision)
        self.assertEqual(recovered["status"],"approved")
        self.assertEqual(recovered["revision"],revoked_revision+1)
        self.assertEqual(r.list_channel_records(out)["records"][0]["value"]["answer"],"Yes")
        self.assertEqual(web.state("alice",self.art,1)[0]["actions"]["poll"]["questions"][0]["answered"],"Yes")

    def test_independent_item_questions_editor_recovery_and_user_lock(self):
        col=r.create_channel("Daily items","collection")["id"]
        out=r.create_channel("Daily decisions","collection",schema=a.RESPONSE_SCHEMA)["id"]
        first={"question_id":"item-1","question":"Review one?","options":["Approve","Reject"]}
        second={"question_id":"item-2","question":"Review two?","options":["Approve","Reject"]}
        r.publish_channel_records(col,{"item-1":first},"one")
        for rid in (self.art,col,out): r.grant_access(rid,"editor","editor")
        b=a.bind_artifact_action(self.art,"daily",col,output_channel_id=out)
        initial=a.submit("alice",self.art,"daily",b["revision"],1,"item-1",1,"Approve")
        r.publish_channel_records(col,{"item-2":second},"two")
        rev=a.revoke_artifact_action(self.art,"daily",b["revision"])["revision"]
        self.assertEqual(web.state("alice",self.art,1)[0]["actions"]["daily"]["status"],"unavailable")
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"requires a new proposal"):
            a.approve_artifact_action(self.art,"daily",rev)
        with self.assertRaises(ValueError):
            a.bind_artifact_action(self.art,"daily",col,expected_revision=rev)
        recovered=a.bind_artifact_action(self.art,"daily",col,output_channel_id=out,expected_revision=rev)
        html='<div id="item1" data-tayori-action="daily" data-tayori-question-id="item-1"></div><div id="item2" data-tayori-action="daily" data-tayori-question-id="item-2"></div>'
        r.update_artifact(self.art,html,1)
        qs={q["question_id"]:q for q in web.state("alice",self.art,2)[0]["actions"]["daily"]["questions"]}
        self.assertEqual(qs["item-1"]["answered"],"Approve")
        self.assertIsNone(qs["item-2"]["answered"])
        # Old revision must not submit a response after recovery.
        with self.assertRaisesRegex(ValueError,"Action changed"):
            a.submit("alice",self.art,"daily",rev,2,"item-2",2,"Reject")
        answer=a.submit("alice",self.art,"daily",recovered["revision"],2,"item-2",2,"Reject")
        records=r.list_channel_records(out)["records"]
        self.assertEqual([(x["value"]["question_id"],x["value"]["answer"]) for x in records],[("item-1","Approve"),("item-2","Reject")])
        self.assertEqual(records[0]["value"]["response_id"],initial["response_id"])
        self.assertEqual(records[1]["value"]["response_id"],answer["response_id"])
        # A real Tayori user/admin revocation is not an agent-managed revocation.
        with r.transaction(True) as c:
            locked=a.change(c,"alice","alice",self.art,"daily",recovered["revision"],"revoke",admin=True)
        self.assertTrue(locked["admin_managed"])
        with self.assertRaisesRegex(ValueError,"controlled by the Tayori user"):
            a.bind_artifact_action(self.art,"daily",col,output_channel_id=out,expected_revision=locked["revision"])
        self.assertEqual(len(r.list_channel_records(out)["records"]),2)

    def test_revoked_cross_owner_consent_and_changed_destination_not_restored_by_editor(self):
        out=r.create_channel("Responses","collection")[ "id"]
        other=r.create_channel("Other responses","collection")[ "id"]
        for rid in (self.art,self.ch,out,other):r.grant_access(rid,"editor","editor")
        b=self.bind(output_channel_id=out)
        rev=a.revoke_artifact_action(self.art,"poll",b["revision"])["revision"]
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"Only the owner"):
            self.bind(output_channel_id=other,expected_revision=rev)
        identity.set("owner")
        r.revoke_access(out,"editor")
        identity.set("editor")
        with self.assertRaises(ValueError):self.bind(output_channel_id=out,expected_revision=rev)
        identity.set("input")
        third=r.create_channel("Third party")[ "id"]
        r.publish_channel(third,self.question,0)
        r.grant_access(third,"owner","viewer");r.grant_access(third,"editor","editor")
        identity.set("owner");r.grant_access(out,"editor","editor")
        pending=a.bind_artifact_action(self.art,"third",third,output_channel_id=out)
        identity.set("input"); approved=a.approve_artifact_action(self.art,"third",pending["revision"])
        revoked=a.revoke_artifact_action(self.art,"third",approved["revision"])
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"Only the owner"):
            a.bind_artifact_action(self.art,"third",third,output_channel_id=out,expected_revision=revoked["revision"])

    def test_editor_cannot_share_unrelated_channels_or_bypass_admin_policy(self):
        out=r.create_channel("Responses","collection")["id"]
        b=self.bind(output_channel_id=out)
        r.grant_access(self.art,"editor","editor")
        r.grant_access(self.ch,"editor","editor")
        r.grant_access(out,"editor","viewer")
        identity.set("editor")
        with self.assertRaises(ValueError): self.bind(output_channel_id=out,expected_revision=1)
        with self.assertRaises(ValueError): a.approve_artifact_action(self.art,"poll",1)
        identity.set("owner"); r.grant_access(out,"editor","editor")
        identity.set("input")
        third=r.create_channel("Third party questions")["id"]
        r.publish_channel(third,self.question,0)
        r.grant_access(third,"owner","viewer"); r.grant_access(third,"editor","editor")
        identity.set("editor")
        pending=a.bind_artifact_action(self.art,"third",third,output_channel_id=out)
        self.assertEqual(pending["status"],"pending")
        self.assertFalse(pending["input_approved"])
        self.assertTrue(pending["output_approved"])
        self.assertEqual(a.approve_artifact_action(self.art,"third",1)["status"],"pending")
        identity.set("input")
        self.assertEqual(a.approve_artifact_action(self.art,"third",2)["status"],"approved")
        identity.set("owner")
        with r.transaction(True) as c:
            art=r.resource(c,"alice",self.art); ch=r.resource(c,"alice",self.ch)
            a.propose(c,"alice","alice",art,ch,"managed",output_channel_id=out,admin=True)
        identity.set("editor")
        with self.assertRaises(ValueError): a.approve_artifact_action(self.art,"managed",1)
        with self.assertRaises(ValueError): a.bind_artifact_action(self.art,"managed",self.ch,output_channel_id=out,expected_revision=1)
        identity.set("owner"); r.revoke_access(out,"editor")
        identity.set("editor")
        self.assertFalse(any(x["alias"]=="poll" for x in a.list_artifact_actions(artifact_id=self.art)))

    def test_invalid_destination_and_collection_ids(self):
        with self.assertRaises(ValueError): self.bind(output_channel_id=self.ch)
        identity.set("output")
        private=r.create_channel("Private","collection")["id"]
        identity.set("owner")
        with self.assertRaises(ValueError): self.bind(output_channel_id=private)
        col=r.create_channel("Questions","collection")["id"]
        r.publish_channel_records(col,{"q-1":self.question,"wrong":self.question|{"question_id":"q-2"}},"batch")
        b=a.bind_artifact_action(self.art,"poll",col)
        self.assertEqual([q["question_id"] for q in web.state("alice",self.art,1)[0]["actions"]["poll"]["questions"]],["q-1"])
        r.grant_access(col,"editor","contributor")
        identity.set("editor")
        r.publish_channel_records(col,{"q-1":self.question},"duplicate")
        self.assertEqual(web.state("alice",self.art,1)[0]["actions"]["poll"]["questions"],[])
        with self.assertRaises(ValueError): self.submit(b)
    def test_browser_authentication_and_manual_create(self):
        app=FastAPI()
        def origin(request):
            if request.headers.get("origin")!="http://testserver": raise HTTPException(403)
        web.install(app,lambda req:{"id":"alice"} if req.headers.get("x-session")=="yes" else None,origin,page)
        c=TestClient(app); headers={"origin":"http://testserver","x-session":"yes"}
        out=r.create_channel("Manual","collection")["id"]
        create={"artifact_id":self.art,"operation":"create","alias":"poll","input_channel_id":self.ch,"output_channel_id":out}
        self.assertEqual(c.post("/dashboard/artifact-action",data=create,headers=headers,follow_redirects=False).status_code,303)
        b=a.list_artifact_actions(artifact_id=self.art)[0]
        self.assertTrue(b["admin_managed"])
        payload={"alias":"poll","action_revision":1,"artifact_revision":1,"question_id":"q-1","question_revision":1,"answer":"Yes"}
        url=f"/dashboard/artifact/{self.art}/action"
        self.assertEqual(c.post(url,json=payload,headers={"origin":"http://testserver"}).status_code,401)
        self.assertEqual(c.post(url,json=payload,headers={"x-session":"yes","origin":"null"}).status_code,403)
        self.assertEqual(c.post(url,json=payload|{"extra":1},headers=headers).status_code,400)
        self.assertEqual(c.post(url,json=payload,headers=headers).status_code,200)
        self.assertEqual(c.post(url,json=payload,headers=headers).json()["replayed"],True)
        self.assertEqual(len(r.list_channel_records(out)["records"]),1)
        self.assertEqual(c.get(f"/dashboard/artifact/{self.art}",headers=headers).status_code,200)
        with self.assertRaises(ValueError): self.bind(expected_revision=b["revision"])
    def test_schema_and_owner_change(self):
        out=r.create_channel("Incompatible","collection",schema={"type":"object","required":["unrelated"]})["id"]
        b=self.bind(output_channel_id=out)
        with self.assertRaises(ValueError): self.submit(b)
        r.transfer_ownership(self.ch,"input")
        with self.assertRaises(ValueError): self.submit(b)

if __name__=="__main__": unittest.main()
