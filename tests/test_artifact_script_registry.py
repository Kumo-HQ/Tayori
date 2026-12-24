"""Permission-scoped script registration, exact consent pins, and explicit JSON projection."""
import base64
import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch

from tayori.artifacts import bindings as b, scripts
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as r

INTEGRITY="sha256-"+base64.b64encode(hashlib.sha256(b"window.example = 1;").digest()).decode()
LIBRARY={"url":"https://cdn.jsdelivr.net/npm/example@1.2.3/dist/index.js","integrity":INTEGRITY,"type":"classic"}
SCHEMA={"type":"object","properties":{
    "public":{"type":"object","x-tayori-bind":"json"},
    "series":{"type":"array","x-tayori-bind":"json","items":{"type":"number"}},
    "hidden":{"type":"object"},
    "label":{"type":"string"},
}}
VALUE={"public":{"title":"Example","values":[{"name":"one","score":42}]},"series":[1,2,3],
       "hidden":{"secret":"never share"},"label":"Scalar label"}


class ScriptRegistryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp.name,"test.db")})
        env.start()
        self.addCleanup(env.stop)
        initialize_database(lambda c:None)
        initialize_database(lambda c:None)
        for scope in ("alice","bob"):
            for name in ("owner","producer","editor","assigner","viewer"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",(scope,name))
        self.addCleanup(workspace.reset,workspace.set("alice"))
        self.addCleanup(identity.reset,identity.set("owner"))
        self.a=r.create_artifact("Widget host")["id"]
        for actor,role in (("viewer","viewer"),("editor","editor"),("assigner","assigner")):
            r.grant_access(self.a,actor,role)
        identity.set("producer")
        self.ch=r.create_channel("Metrics",schema=SCHEMA)["id"]
        r.grant_access(self.ch,"owner","viewer")
        r.publish_channel(self.ch,VALUE,0)
        identity.set("owner")
        b.bind_artifact_channel(self.a,"metrics",self.ch,{"data":"public","series":"series","label":"label"})
        identity.set("producer")
        b.approve_artifact_binding(self.a,"metrics",1)
        identity.set("owner")

    def register(self,revision=0,fields=None,alias="widget"):
        return scripts.set_artifact_script(self.a,alias,[LIBRARY],"window.render = data => data;",
            {"value":"metrics.data"} if fields is None else fields,["https://cdn.example.com"],revision)

    def widget_payload(self):
        with r.transaction() as c:
            a=r.resource(c,"alice",self.a)
            record=scripts.resolve(c,a,"widget")
            self.assertIsNotNone(record)
            return scripts.project_data(record,b.data(c,a))

    def test_structured_projection_is_explicit_bounded_and_selected(self):
        contract=r.get_channel_schema(self.ch)["bindable_fields"]
        self.assertEqual(contract,{"public":["json"],"series":["json"],"label":["string"]})
        with self.assertRaisesRegex(ValueError,"declared scalar"):
            b.bind_artifact_channel(self.a,"bad",self.ch,{"private":"hidden"})
        result=b.get_artifact_data(self.a)["bindings"]["metrics"]["data"]
        self.assertEqual(result,{"data":VALUE["public"],"series":VALUE["series"],"label":VALUE["label"]})
        self.register()
        self.assertEqual(self.widget_payload(),{"value":VALUE["public"]})
        self.assertNotIn("hidden",str(self.widget_payload()))
        self.assertNotIn("label",self.widget_payload())
        self.register(1,{"value":"metrics.series","label":"metrics.label"})
        self.assertEqual(self.widget_payload(),{"value":[1,2,3],"label":"Scalar label"})
        with self.assertRaisesRegex(ValueError,"currently approved"):
            self.register(2,{"value":"metrics.hidden"})
        with self.assertRaisesRegex(ValueError,"safe names"):
            self.register(2,{"value":"metrics.data.title"})
        huge={"long":"a "*40000}
        deep={}
        cursor=deep
        for _ in range(18):
            cursor["a"]={}
            cursor=cursor["a"]
        for value in (huge,deep,{"__proto__":{"x":1}},[0]*4097,{"prototype":1}):
            self.assertEqual(b.project({"x":value},{"result":"x"},{"x":["json"]}),{"result":None})
        self.assertEqual(b.project({"x":{"a":1}},{"result":"x"}),{"result":None})
        self.assertEqual(len(b.project({"x":"a "*400},{"result":"x"})["result"].encode()),515)

    def test_owner_only_registration_and_admin_overrides(self):
        original=self.register()
        self.assertEqual(original["revision"],1)
        self.assertEqual(scripts.list_artifact_scripts(self.a)["capability"],"sandboxed_artifact_scripts_v1")
        for actor in ("viewer","editor","assigner","producer"):
            identity.set(actor)
            with self.assertRaises(ValueError):
                self.register(1)
            with self.assertRaises(ValueError):
                scripts.revoke_artifact_script(self.a,"widget",1)
        identity.set("viewer")
        self.assertNotIn("script",scripts.list_artifact_scripts(self.a)["scripts"][0])
        workspace.set("bob")
        with self.assertRaises(ValueError):
            scripts.list_artifact_scripts(self.a)
        with self.assertRaises(ValueError):
            scripts.admin_list("bob",self.a)
        workspace.set("alice")
        identity.set("owner")
        self.assertIn("script",scripts.list_artifact_scripts(self.a)["scripts"][0])
        with self.assertRaisesRegex(ValueError,"revision conflict"):
            self.register(0)
        admin=scripts.admin_set("alice",self.a,"widget",[],"console.log('user');",{},[],1)
        self.assertTrue(admin["admin_managed"])
        self.assertEqual(admin["revision"],2)
        with self.assertRaisesRegex(ValueError,"controlled"):
            self.register(2)
        self.assertEqual(scripts.admin_revoke("alice",self.a,"widget",2)["status"],"revoked")
        self.assertEqual(scripts.admin_list("alice",self.a)[0]["revision"],3)

    def test_editors_direct_data_free_only_and_revision_access(self):
        identity.set("editor")
        first=self.register(fields={})
        self.assertEqual(first["revision"],1)
        self.assertEqual(first["status"],"active")
        self.assertEqual(first["editor_actor"],"editor")
        self.assertIs(scripts.list_artifact_scripts(self.a)["direct_editor_data_free"],True)
        self.assertEqual(self.widget_payload(),{})
        self.assertIn("script",scripts.list_artifact_scripts(self.a)["scripts"][0])
        with self.assertRaisesRegex(ValueError,"revision conflict"):
            self.register(fields={})
        with self.assertRaisesRegex(ValueError,"cannot access projected data"):
            self.register(1)
        second=self.register(1,fields={})
        self.assertEqual(second["revision"],2)
        identity.set("assigner")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(2,fields={})
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            scripts.revoke_artifact_script(self.a,"widget",2)
        other=self.register(fields={},alias="assigner_widget")
        self.assertEqual(other["editor_actor"],"assigner")
        identity.set("viewer")
        self.assertNotIn("script",scripts.list_artifact_scripts(self.a)["scripts"][0])
        with self.assertRaises(ValueError):
            self.register(fields={},alias="view_widget")
        identity.set("editor")
        revoked=scripts.revoke_artifact_script(self.a,"widget",2)
        self.assertEqual((revoked["status"],revoked["revision"]),("revoked",3))
        self.assertEqual(self.register(3,fields={})["revision"],4)

    def test_owner_protected_registrations_even_without_data(self):
        self.register(fields={},alias="owner_public")
        self.register()
        identity.set("editor")
        for alias in ("owner_public","widget"):
            with self.assertRaisesRegex(ValueError,"own directly registered"):
                self.register(1,fields={},alias=alias)
            with self.assertRaisesRegex(ValueError,"own directly registered"):
                scripts.revoke_artifact_script(self.a,alias,1)
        draft=scripts.propose_artifact_script(self.a,"approved_public",[], "window.render=()=>1;",{},[])
        identity.set("owner")
        approved=scripts.approve_artifact_script_proposal(self.a,draft["proposal_id"])["registration"]
        self.assertIsNone(approved["editor_actor"])
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(1,fields={},alias="approved_public")
        self.register(fields={},alias="editor_public")
        identity.set("owner")
        takeover=self.register(1,fields={"value":"metrics.data"},alias="editor_public")
        self.assertIsNone(takeover["editor_actor"])
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(2,fields={},alias="editor_public")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            scripts.revoke_artifact_script(self.a,"editor_public",2)

    def test_editor_loss_and_owner_revocation_do_not_silently_revive(self):
        identity.set("editor");self.register(fields={})
        identity.set("owner")
        r.grant_access(self.a,"editor","viewer")
        item=scripts.list_artifact_scripts(self.a)["scripts"][0]
        self.assertEqual((item["status"],item["revision"]),("revoked",2))
        r.grant_access(self.a,"editor","editor")
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["status"],"revoked")
        identity.set("editor")
        self.assertEqual(self.register(2,fields={})["revision"],3)
        identity.set("owner")
        scripts.revoke_artifact_script(self.a,"widget",3)
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(4,fields={})
        self.register(fields={},alias="transfer")
        identity.set("owner")
        r.transfer_ownership(self.a,"assigner")
        identity.set("assigner")
        r.grant_access(self.a,"editor","editor")
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(2,fields={},alias="transfer")

    def test_direct_registration_does_not_require_approval_of_prior_pending_proposal(self):
        identity.set("editor")
        draft=scripts.propose_artifact_script(self.a,"widget",[], "window.proposed=1;",{},[])
        self.assertEqual(draft["status"],"pending")
        registered=self.register(fields={})
        self.assertEqual((registered["revision"],registered["status"]),(1,"active"))
        self.assertEqual(scripts.list_artifact_script_proposals(self.a)[0]["status"],"pending")
        identity.set("owner")
        with self.assertRaisesRegex(ValueError,"revision conflict"):
            scripts.approve_artifact_script_proposal(self.a,draft["proposal_id"])
        identity.set("editor")
        rejected=scripts.reject_artifact_script_proposal(self.a,draft["proposal_id"])
        self.assertEqual(rejected["proposal"]["status"],"rejected")
        current=scripts.list_artifact_scripts(self.a)["scripts"][0]
        self.assertEqual((current["revision"],current["status"],current["script"]),
                         (1,"active",registered["script"]))

    def test_owner_can_lock_already_revoked_editor_alias(self):
        identity.set("editor")
        self.register(fields={})
        scripts.revoke_artifact_script(self.a,"widget",1)
        identity.set("owner")
        protected=scripts.revoke_artifact_script(self.a,"widget",2)
        self.assertEqual(protected["revision"],3)
        self.assertIsNone(protected["editor_actor"])
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(3,fields={})

    def test_legacy_registration_migration_defaults_owner_managed(self):
        self.register(fields={})
        with r.transaction(True) as c:
            c.execute("ALTER TABLE artifact_scripts DROP COLUMN editor_actor")
        initialize_database(lambda c:None)
        self.assertIsNone(scripts.list_artifact_scripts(self.a)["scripts"][0]["editor_actor"])
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(1,fields={})

    def test_removed_editor_cannot_reclaim_old_alias_by_name_reuse(self):
        identity.set("editor")
        self.register(fields={})
        identity.set("owner")
        with r.transaction(True) as c:
            r.remove_participant(c,"alice","editor")
            c.execute("DELETE FROM participants WHERE owner=? AND name=?",("alice","editor"))
            c.execute("INSERT INTO participants(owner,name) VALUES (?,?)",("alice","editor"))
        r.grant_access(self.a,"editor","editor")
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(2,fields={})
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["status"],"revoked")

    def test_removed_editor_alias_is_forgotten_even_without_grant_row(self):
        identity.set("editor")
        self.register(fields={})
        identity.set("owner")
        r.revoke_access(self.a,"editor")
        with r.transaction(True) as c:
            # A previously blocked grant can be absent from the active roster.
            c.execute("DELETE FROM shared_grants WHERE resource_id=? AND participant=?",(self.a,"editor"))
            r.remove_participant(c,"alice","editor")
            c.execute("DELETE FROM participants WHERE owner=? AND name=?",("alice","editor"))
            c.execute("INSERT INTO participants(owner,name) VALUES (?,?)",("alice","editor"))
        r.grant_access(self.a,"editor","editor")
        identity.set("editor")
        with self.assertRaisesRegex(ValueError,"own directly registered"):
            self.register(2,fields={})
        self.assertIsNone(scripts.list_artifact_scripts(self.a)["scripts"][0]["editor_actor"])

    def test_consent_revision_pin_revoke_and_channel_recreation(self):
        self.register()
        self.assertEqual(self.widget_payload(),{"value":VALUE["public"]})
        identity.set("producer")
        b.revoke_artifact_binding(self.a,"metrics",2)
        identity.set("owner")
        self.assertEqual(self.widget_payload(),{"value":None})
        b.bind_artifact_channel(self.a,"metrics",self.ch,{"data":"public"},3)
        identity.set("producer")
        b.approve_artifact_binding(self.a,"metrics",4)
        identity.set("owner")
        self.assertEqual(self.widget_payload(),{"value":None})
        self.register(1)
        self.assertEqual(self.widget_payload(),{"value":VALUE["public"]})
        identity.set("producer")
        r.delete_resource(self.ch,True)
        identity.set("owner")
        self.assertEqual(self.widget_payload(),{"value":None})
        new=r.create_channel("Recreated",schema=SCHEMA)["id"]
        r.publish_channel(new,VALUE,0)
        b.bind_artifact_channel(self.a,"metrics",new,{"data":"public"})
        self.assertEqual(self.widget_payload(),{"value":None})

    def test_recreated_binding_with_same_revision_does_not_revive_old_consent(self):
        first=r.create_channel("Old owner snapshot",schema=SCHEMA)["id"]
        r.publish_channel(first,VALUE,0)
        self.assertEqual(b.bind_artifact_channel(self.a,"local",first,{"data":"public"})["revision"],1)
        self.register(fields={"value":"local.data"})
        self.assertEqual(self.widget_payload(),{"value":VALUE["public"]})
        r.delete_resource(first,True)
        second=r.create_channel("Other owner snapshot",schema=SCHEMA)["id"]
        r.publish_channel(second,VALUE,0)
        self.assertEqual(b.bind_artifact_channel(self.a,"local",second,{"data":"public"})["revision"],1)
        self.assertEqual(self.widget_payload(),{"value":None})

    def test_collection_projection_only_shares_approved_columns(self):
        col=r.create_channel("Generic collection","collection",schema=SCHEMA)["id"]
        r.publish_channel_records(col,{"r1":VALUE},"once")
        b.bind_artifact_channel(self.a,"events",col,{"public":"public"})
        self.register(fields={"rows":"events.items"})
        self.assertEqual(self.widget_payload(),{"rows":[{"public":VALUE["public"]}]})
        with self.assertRaisesRegex(ValueError,"currently approved"):
            self.register(1,fields={"rows":"events.public"})

    def test_transfer_and_delete_revoke_script(self):
        self.register()
        r.transfer_ownership(self.a,"editor")
        identity.set("editor")
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["status"],"revoked")
        r.transfer_ownership(self.a,"owner")
        identity.set("owner")
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["status"],"revoked")
        r.delete_resource(self.a,True)
        with r.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM artifact_scripts WHERE artifact_id=?",(self.a,)).fetchone()[0],0)

    def test_schema_change_cannot_silently_broaden_structured_consent(self):
        identity.set("producer")
        with self.assertRaisesRegex(ValueError,"structured JSON consent"):
            r.set_channel_schema(self.ch,None,1)
        with self.assertRaisesRegex(ValueError,"structured JSON consent"):
            r.set_channel_schema(self.ch,{"type":"object","properties":{"public":{"type":"object"},"series":{"type":"array"},"label":{"type":"string"}}},1)
        # An existing flexible scalar path cannot become a whole-object projection.
        flexible=r.create_channel("Scalar first")["id"]
        r.grant_access(flexible,"owner","viewer")
        r.publish_channel(flexible,{"x":{"secret":42}},0)
        identity.set("owner")
        b.bind_artifact_channel(self.a,"legacy",flexible,{"x":"x"})
        identity.set("producer")
        b.approve_artifact_binding(self.a,"legacy",1)
        with self.assertRaisesRegex(ValueError,"structured JSON consent"):
            r.set_channel_schema(flexible,{"type":"object","properties":{"x":{"type":"object","x-tayori-bind":"json"}}},0)
        with self.assertRaisesRegex(ValueError,"named object or array"):
            r.create_channel("Invalid marker",schema={"type":"object","x-tayori-bind":"json"})
        with self.assertRaisesRegex(ValueError,"named object or array"):
            r.create_channel("Invalid marker",schema={"type":"object","properties":{"x":{"type":"string","x-tayori-bind":"json"}}})

    def propose(self, alias="widget", revision=0):
        return scripts.propose_artifact_script(self.a,alias,[LIBRARY],"window.render = data => data;",
            {"value":"metrics.data"},["https://cdn.example.com"],revision)

    def test_editor_proposal_inert_and_exact_owner_approval(self):
        identity.set("editor")
        draft=self.propose()
        pid=draft["proposal_id"]
        self.assertEqual(draft["status"],"pending")
        self.assertEqual(draft["expected_revision"],0)
        self.assertEqual(draft["proposer"],"editor")
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"],[])
        with r.transaction() as c:
            a=r.resource(c,"alice",self.a)
            self.assertIsNone(scripts.resolve(c,a,"widget"))
        self.assertEqual(scripts.list_artifact_script_proposals(self.a)[0]["proposal_id"],pid)
        with self.assertRaises(ValueError):
            scripts.approve_artifact_script_proposal(self.a,pid)
        identity.set("assigner")
        self.assertEqual(scripts.list_artifact_script_proposals(self.a),[])
        with self.assertRaises(ValueError):
            scripts.approve_artifact_script_proposal(self.a,pid)
        identity.set("viewer")
        with self.assertRaises(ValueError):
            scripts.list_artifact_script_proposals(self.a)
        identity.set("owner")
        self.assertEqual(scripts.list_artifact_script_proposals(self.a)[0]["script"],draft["script"])
        result=scripts.approve_artifact_script_proposal(self.a,pid)
        self.assertEqual(result["proposal"]["status"],"approved")
        self.assertEqual(result["registration"]["revision"],1)
        self.assertEqual(result["registration"]["script"],draft["script"])
        self.assertEqual(self.widget_payload(),{"value":VALUE["public"]})
        with self.assertRaises(ValueError):
            scripts.approve_artifact_script_proposal(self.a,pid)

    def test_proposal_stale_active_and_rejection_leave_script_unchanged(self):
        self.register()
        identity.set("assigner")
        draft=self.propose(revision=1)
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["revision"],1)
        identity.set("owner")
        self.register(1,fields={"new":"metrics.label"})
        with self.assertRaisesRegex(ValueError,"revision conflict"):
            scripts.approve_artifact_script_proposal(self.a,draft["proposal_id"])
        self.assertEqual(self.widget_payload(),{"new":"Scalar label"})
        rejected=scripts.reject_artifact_script_proposal(self.a,draft["proposal_id"])
        self.assertEqual(rejected["proposal"]["status"],"rejected")
        self.assertIsNone(rejected["registration"])
        self.assertEqual(scripts.list_artifact_scripts(self.a)["scripts"][0]["revision"],2)
        identity.set("editor")
        draft=self.propose(revision=2)
        self.assertEqual(scripts.reject_artifact_script_proposal(self.a,draft["proposal_id"])["proposal"]["status"],"rejected")

    def test_proposal_binding_consent_rechecked_and_admin_flow(self):
        identity.set("editor")
        old=self.propose()
        identity.set("producer")
        b.revoke_artifact_binding(self.a,"metrics",2)
        identity.set("owner")
        b.bind_artifact_channel(self.a,"metrics",self.ch,{"data":"public"},3)
        identity.set("producer")
        b.approve_artifact_binding(self.a,"metrics",4)
        identity.set("owner")
        with self.assertRaisesRegex(ValueError,"consent changed"):
            scripts.approve_artifact_script_proposal(self.a,old["proposal_id"])
        with self.assertRaisesRegex(ValueError,"consent changed"):
            scripts.admin_approve_proposal("alice",self.a,old["proposal_id"])
        identity.set("editor")
        new=self.propose()
        self.assertEqual(len(scripts.admin_list_proposals("alice",self.a)),2)
        applied=scripts.admin_approve_proposal("alice",self.a,new["proposal_id"])
        self.assertTrue(applied["registration"]["admin_managed"])
        self.assertEqual(applied["proposal"]["status"],"approved")
        declined=scripts.admin_reject_proposal("alice",self.a,old["proposal_id"])
        self.assertEqual(declined["proposal"]["status"],"rejected")
        with self.assertRaises(ValueError):
            scripts.admin_list_proposals("bob",self.a)

    def test_proposal_author_revocation_transfer_and_cleanup(self):
        identity.set("editor")
        draft=self.propose()
        identity.set("owner")
        r.revoke_access(self.a,"editor")
        with self.assertRaisesRegex(ValueError,"no longer authorized"):
            scripts.approve_artifact_script_proposal(self.a,draft["proposal_id"])
        r.grant_access(self.a,"editor","editor")
        r.transfer_ownership(self.a,"assigner")
        identity.set("assigner")
        self.assertEqual(scripts.list_artifact_script_proposals(self.a)[0]["status"],"invalidated")
        with self.assertRaises(ValueError):
            scripts.approve_artifact_script_proposal(self.a,draft["proposal_id"])
        r.transfer_ownership(self.a,"owner")
        identity.set("owner")
        self.assertEqual(scripts.list_artifact_script_proposals(self.a)[0]["status"],"invalidated")
        r.delete_resource(self.a,True)
        with r.transaction() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM artifact_script_proposals WHERE artifact_id=?",(self.a,)).fetchone()[0],0)

    def test_url_integrity_and_script_input_rules(self):
        self.assertEqual(scripts.public_url("https://CDN.EXAMPLE.COM:443/",True),"https://cdn.example.com")
        self.assertEqual(scripts.integrity(INTEGRITY),INTEGRITY)
        package="https://cdn.jsdelivr.net/npm/@scope/example@1.2.3/element.js"
        self.assertEqual(scripts.public_url(package),package)
        for invalid in ("http://cdn.example.com/x.js","https://127.0.0.1/x.js","https://localhost/x.js",
                        "https://app.local/x.js","https://user:pw@cdn.example.com/x.js","https://cdn.example.com:444/x.js",
                        "https://cdn.example.com/x.js?secret=1","https://cdn.example.com/x.js#fragment",
                        "https://cdn.example.com/x.js;script-src *","https://cdn.example.com/files/",
                        "https://cdn.example.com/../x.js","https://cdn.example.com/x%2Ffoo.js","https://cdn.example.com/a\\b.js"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    scripts.public_url(invalid)
        for invalid in ("sha1-"+INTEGRITY.split("-",1)[-1],"sha256-bad","",INTEGRITY+" "+INTEGRITY):
            with self.assertRaises(ValueError):
                scripts.integrity(invalid)
        for source in ("</ScRiPt><script>bad</script>","<!-- comment","x "*20000,"\x00"):
            with self.assertRaises(ValueError):
                scripts.set_artifact_script(self.a,"bad",[LIBRARY],source,{},[],0)
        with self.assertRaises(ValueError):
            scripts.set_artifact_script(self.a,"bad",[LIBRARY],"console.log(1)",{},["https://cdn.example.com/foo"],0)
        with self.assertRaises(ValueError):
            scripts.set_artifact_script(self.a,"bad",[dict(LIBRARY,integrity="sha256-bad")],"console.log(1)",{},[],0)

if __name__=="__main__":
    unittest.main()
