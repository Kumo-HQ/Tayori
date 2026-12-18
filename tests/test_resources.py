"""Shared resource access, data and source revision regression tests."""
import os
import tempfile
import unittest
from unittest.mock import patch
from tayori.core.database import run
from tayori.core.identity import identity, workspace
from tayori.core.migrations import initialize_database
from tayori.resources import service as s

class SharedResources(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{"DATABASE_PATH":os.path.join(temp.name,"test.db")})
        env.start()
        self.addCleanup(env.stop)
        initialize_database(lambda c:None)
        initialize_database(lambda c:None)
        for scope in ("alice","bob"):
            for name in ("creator","reader","writer"):
                run("INSERT INTO participants(owner,name) VALUES (?,?)",(scope,name))
        self.addCleanup(workspace.reset,workspace.set("alice"))
        self.addCleanup(identity.reset,identity.set("creator"))

    def test_owner_delete_and_hub_detach(self):
        from tayori.artifacts import bindings, images, web
        from tayori.attachments.storage import store_attachment
        hub=s.create_hub("Disposable hub")["id"]
        channel=s.create_channel("Metrics",hub_id=hub,schema={"type":"object","properties":{"cpu":{"type":"number"}}})["id"]
        s.publish_channel(channel,{"cpu":42},0)
        artifact=s.create_artifact("Dashboard")["id"]
        s.update_artifact(artifact,"<h1>Test</h1>",0)
        bindings.bind_artifact_channel(artifact,"metrics",channel,{"cpu":"cpu"})
        image=store_attachment("test.png","image/png",b"fixture")["id"]
        images.link_artifact_image(artifact,image)
        for rid in (hub,artifact,channel):
            s.grant_access(rid,"reader","assigner")
            s.grant_access(rid,"writer","editor")
            for actor in ("reader","writer"):
                identity.set(actor)
                with self.assertRaises(ValueError): s.delete_resource(rid,True)
            identity.set("creator")
        with self.assertRaises(ValueError): s.delete_resource(artifact,False)
        workspace.set("bob")
        with self.assertRaises(ValueError): s.delete_resource(artifact,True)
        with self.assertRaises(ValueError): s.admin_delete("bob",artifact)
        workspace.set("alice")
        identity.set("writer")
        child=s.create_channel("Other owner",hub_id=hub)["id"]
        s.publish_channel(child,{"other":1},0)
        identity.set("creator")
        self.assertEqual(s.delete_resource(hub,True)["detached_channels"],2)
        self.assertIsNone(s.get_channel(channel)["hub_id"])
        self.assertEqual(s.get_channel(channel)["revision"]["value"],{"cpu":42})
        self.assertEqual(s.list_permissions(channel)["grants"][0]["role"],"assigner")
        identity.set("writer")
        self.assertIsNone(s.get_channel(child)["hub_id"])
        self.assertEqual(s.get_channel(child)["revision"]["value"],{"other":1})
        identity.set("creator")
        self.assertEqual(web.state("alice",artifact,-1)[0]["bindings"]["metrics"]["data"],{"cpu":42})
        self.assertTrue(s.delete_resource(artifact,True)["deleted"])
        with self.assertRaises(ValueError): web.state("alice",artifact,-1)
        with self.assertRaises(ValueError): s.get_artifact(artifact)
        self.assertEqual(s.get_channel(channel)["revision"]["value"],{"cpu":42})
        with s.transaction() as c:
            for table,col in (("shared_grants","resource_id"),("shared_activity","resource_id"),("shared_versions","resource_id"),("artifact_images","artifact_id"),("artifact_bindings","artifact_id")):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table} WHERE {col}=?",(artifact,)).fetchone()[0],0)
            self.assertIsNotNone(c.execute("SELECT 1 FROM attachments WHERE id=?",(image,)).fetchone())
        second=s.create_artifact("Other dashboard")["id"]
        bindings.bind_artifact_channel(second,"metrics",channel,{"cpu":"cpu"})
        self.assertTrue(s.admin_delete("alice",channel)["deleted"])
        self.assertEqual(web.state("alice",second,-1)[0]["bindings"],{})
        self.assertEqual(s.list_permissions(second)["owner"],"creator")
        collection=s.create_channel("Events","collection",schema={"type":"object"})["id"]
        s.publish_channel_records(collection,{"a":{"label":"event"}},"one")
        s.delete_resource(collection,True)
        with s.transaction() as c:
            for table in ("shared_records","shared_operations","channel_schema_versions"):
                self.assertEqual(c.execute(f"SELECT count(*) FROM {table} WHERE resource_id=?",(collection,)).fetchone()[0],0)

    def test_optional_channel_schema(self):
        schema={"type":"object","properties":{"cpu":{"type":"number","minimum":0,"maximum":100},"meta":{"type":"object","properties":{"online":{"type":"boolean"}}}},"required":["cpu"],"additionalProperties":False}
        channel=s.create_channel("Schema metrics",schema=schema)
        ch=channel["id"]
        self.assertEqual(channel["schema_version"],1)
        self.assertEqual(s.get_channel_schema(ch)["bindable_fields"],{"cpu":["number"],"meta.online":["boolean"]})
        s.grant_access(ch,"writer","contributor")
        identity.set("writer")
        self.assertEqual(s.get_channel(ch)["schema"],schema)
        with self.assertRaises(ValueError): s.set_channel_schema(ch,None,1)
        with self.assertRaisesRegex(ValueError,"channel schema"): s.publish_channel(ch,{"cpu":"25"},0)
        self.assertEqual(s.get_channel(ch)["version"],0)
        s.publish_channel(ch,{"cpu":25},0)
        identity.set("creator")
        with self.assertRaisesRegex(ValueError,"channel schema"): s.set_channel_schema(ch,{"type":"string"},1)
        with self.assertRaisesRegex(ValueError,"revision conflict"): s.set_channel_schema(ch,None,0)
        for bad in ({"$ref":"https://invalid.example/schema"}, {"type":"string","pattern":"(a+)+"}, {"type":"object","properties":{"cpu":{}}}, {"type":"bogus"}):
            with self.assertRaises(ValueError): s.set_channel_schema(ch,bad,1)
        self.assertEqual(s.get_channel_schema(ch)["schema_version"],1)
        self.assertEqual(s.set_channel_schema(ch,None,1)["schema_version"],2)
        s.publish_channel(ch,{"free":"yes"},1)
        self.assertEqual(s.get_channel_schema(ch,1)["schema"],schema)
        self.assertEqual(s.get_channel_schema(ch,0)["schema_version"],0)
        initialize_database(lambda c:None)
        self.assertEqual(s.get_channel_schema(ch)["schema_version"],2)
        self.assertEqual(s.get_channel(ch,1)["revision"]["value"],{"cpu":25})
        workspace.set("bob")
        with self.assertRaises(ValueError): s.get_channel_schema(ch)
        with self.assertRaises(ValueError): s.admin_set_schema("bob",ch,None,2)

    def test_collection_schema_atomic_and_existing_data(self):
        schema={"type":"object","properties":{"label":{"type":"string"}},"required":["label"]}
        ch=s.create_channel("Records","collection")["id"]
        s.publish_channel_records(ch,{"old":{"label":5}},"first")
        with self.assertRaises(ValueError): s.set_channel_schema(ch,schema,0)
        s.publish_channel_records(ch,{"old":{"label":"valid"}},"repair")
        self.assertEqual(s.admin_set_schema("alice",ch,schema,0)["schema_version"],1)
        before=s.list_channel_records(ch)
        with self.assertRaisesRegex(ValueError,"channel schema"): s.publish_channel_records(ch,{"new":{"label":"valid"},"bad":{"label":1}},"batch")
        self.assertEqual(s.list_channel_records(ch),before)
        s.publish_channel_records(ch,{"new":{"label":"valid"}},"batch")
        self.assertEqual(len(s.list_channel_records(ch)["records"]),2)
        self.assertEqual(s.set_channel_schema(ch,schema,1)["schema_version"],1)
        with self.assertRaises(ValueError): s.create_channel("bad",schema={"type":"INVALID"})
        self.assertNotIn("bad",[x["title"] for x in s.list_resources()])

    def test_roles_isolation_and_user_override(self):
        hub=s.create_hub("Lab")
        ch=s.create_channel("Metrics",hub_id=hub["id"])["id"]
        self.assertEqual(s.list_permissions(ch)["owner"],"creator")
        s.grant_access(hub["id"],"reader","editor")
        identity.set("reader")
        self.assertEqual([r["id"] for r in s.list_resources()], [hub["id"]])
        with self.assertRaises(ValueError): s.get_channel(ch)
        child=s.create_channel("Reader's channel",hub_id=hub["id"])
        self.assertEqual(child["owner"],"reader")
        identity.set("creator")
        s.grant_access(ch,"reader","viewer")
        identity.set("reader")
        self.assertIsNone(s.get_channel(ch)["revision"])
        with self.assertRaises(ValueError): s.publish_channel(ch,{"cpu":45},0)
        with self.assertRaises(ValueError): s.grant_access(ch,"writer","editor")
        workspace.set("bob")
        self.assertEqual(s.list_resources(),[])
        with self.assertRaises(ValueError): s.get_channel(ch)
        workspace.set("alice")
        identity.set("creator")
        s.admin_change("alice",ch,"reader","revoke")
        with self.assertRaises(ValueError): s.grant_access(ch,"reader","editor")
        with self.assertRaises(ValueError): s.transfer_ownership(ch,"reader")
        identity.set("reader")
        with self.assertRaises(ValueError): s.get_channel(ch)
        s.admin_change("alice",ch,"reader","grant","contributor")
        self.assertEqual(s.publish_channel(ch,{"cpu":45},0)["version"],1)
        with self.assertRaises(ValueError): s.publish_channel(ch,{},0)
        self.assertEqual(s.get_channel(ch,1)["revision"]["value"],{"cpu":45})

    def test_assigner_and_atomic_roster(self):
        from tayori.core.database import db
        # Simulate a deployed database's pre-assigner CHECK constraint and retained grant.
        old=s.create_hub("Old hub")["id"]
        s.grant_access(old,"reader","viewer")
        with s.transaction(True) as c:
            c.execute("ALTER TABLE shared_grants RENAME TO temp_grants")
            c.execute("""CREATE TABLE shared_grants(resource_id TEXT NOT NULL,participant TEXT NOT NULL,
                      role TEXT NOT NULL CHECK(role IN ('viewer','contributor','editor','blocked')),
                      admin_managed INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(resource_id,participant))""")
            c.execute("INSERT INTO shared_grants SELECT * FROM temp_grants")
            c.execute("DROP TABLE temp_grants")
        initialize_database(lambda c:None)
        initialize_database(lambda c:None)
        self.assertEqual(s.list_permissions(old)["grants"][0]["role"],"viewer")
        run("INSERT INTO participants(owner,name) VALUES (?,?)",("alice","peer"))
        run("INSERT INTO participants(owner,name) VALUES (?,?)",("alice","extra"))
        rid=s.admin_create("alice","channel","Shared","snapshot",grants={"creator":"assigner","reader":"viewer","peer":"assigner"})["id"]
        self.assertEqual(s.get_channel(rid)["role"],"assigner")
        self.assertEqual(s.publish_channel(rid,{"cpu":1},0)["version"],1)
        s.grant_access(rid,"writer","contributor")
        self.assertEqual(len(s.list_permissions(rid)["grants"]),4)
        self.assertTrue(s.list_activity(rid))
        for target,role in (("reader","editor"),("writer","assigner"),("peer","viewer"),("creator","viewer")):
            with self.assertRaises(ValueError): s.grant_access(rid,target,role)
        with self.assertRaises(ValueError): s.transfer_ownership(rid,"writer")
        with self.assertRaises(ValueError): s.revoke_access(rid,"peer")
        s.revoke_access(rid,"writer")
        s.admin_update_roster("alice",rid,{"writer":"editor","extra":"viewer"},{"writer":"blocked","extra":"blocked"})
        with self.assertRaises(ValueError): s.revoke_access(rid,"writer")
        with self.assertRaises(ValueError): s.admin_update_roster("alice",rid,{"writer":"viewer","extra":"editor"},{"writer":"editor","extra":"blocked"})
        self.assertEqual({g["participant"]:g["role"] for g in s.list_permissions(rid)["grants"]}["writer"],"editor")
        identity.set("writer")
        with self.assertRaises(ValueError): s.grant_access(rid,"reader","editor")
        workspace.set("bob"); identity.set("creator")
        with self.assertRaises(ValueError): s.grant_access(rid,"reader","editor")

    def test_artifact_and_orphan(self):
        rid=s.create_artifact("<script>test</script>")["id"]
        s.update_artifact(rid,"<h1>Home</h1>",0)
        s.grant_access(rid,"writer","contributor")
        identity.set("writer")
        with self.assertRaises(ValueError): s.update_artifact(rid,"<h2>Wrong</h2>",1)
        identity.set("creator")
        s.grant_access(rid,"writer","editor")
        identity.set("writer")
        s.update_artifact(rid,"<script>never execute</script>",1)
        with self.assertRaises(ValueError): s.update_artifact(rid,"old",1)
        self.assertEqual(s.get_artifact(rid,1)["revision"]["value"],"<h1>Home</h1>")
        identity.set("creator")
        s.transfer_ownership(rid,"writer")
        with self.assertRaises(ValueError): s.get_artifact(rid)
        identity.set("writer")
        self.assertEqual(s.list_permissions(rid)["owner"],"writer")
        with s.transaction(True) as c:
            s.remove_participant(c,"alice","writer")
            c.execute("DELETE FROM participants WHERE owner='alice' AND name='writer'")
            c.execute("INSERT INTO participants(owner,name) VALUES ('alice','writer')")
        with self.assertRaises(ValueError): s.get_artifact(rid)
        self.assertIsNone(s.admin_resources("alice")[0]["resource"]["owner"])
        s.admin_change("alice",rid,"reader","transfer")
        identity.set("reader")
        self.assertEqual(s.get_artifact(rid)["version"],2)
        self.assertTrue(any(x["action"]=="owner_removed" for x in s.list_activity(rid)))
        s.admin_change("alice",rid,"reader","revoke")
        with self.assertRaises(ValueError): s.get_artifact(rid)
        self.assertIsNone(s.admin_resources("alice")[0]["resource"]["owner"])

    def test_collection(self):
        rid=s.create_channel("Events","collection")["id"]
        s.grant_access(rid,"writer","contributor")
        s.publish_channel_records(rid,{"a":{"title":"One"},"b":{"title":"Two"}},"batch1")
        self.assertTrue(s.publish_channel_records(rid,{"b":{"title":"Two"},"a":{"title":"One"}},"batch1")["replayed"])
        with self.assertRaises(ValueError): s.publish_channel_records(rid,{"a":42},"batch1")
        identity.set("writer")
        s.publish_channel_records(rid,{"a":{"title":"Other producer"}},"batch1")
        first=s.list_channel_records(rid,limit=1)
        second=s.list_channel_records(rid,after=first["next_cursor"])
        self.assertTrue(first["has_more"])
        self.assertFalse(second["has_more"])
        self.assertEqual(len(second["records"]),2)
        self.assertEqual({x["producer"] for x in second["records"]},{"creator","writer"})
        identity.set("creator")
        s.publish_channel_records(rid,{"a":{"title":"Updated"}},"batch2")
        delta=s.list_channel_records(rid,second["next_cursor"])
        self.assertEqual(len(delta["records"]),1)
        self.assertEqual(delta["records"][0]["value"],{"title":"Updated"})
        s.revoke_access(rid,"writer")
        identity.set("writer")
        with self.assertRaises(ValueError): s.list_channel_records(rid)
        # Re-registering a deleted participant name cannot overwrite its old record.
        with s.transaction(True) as c:
            s.remove_participant(c,"alice","writer")
            c.execute("DELETE FROM participants WHERE owner='alice' AND name='writer'")
            c.execute("INSERT INTO participants(owner,name) VALUES ('alice','writer')")
        identity.set("creator")
        s.grant_access(rid,"writer","contributor")
        identity.set("writer")
        s.publish_channel_records(rid,{"a":{"title":"New identity"}},"batch1")
        rows=s.list_channel_records(rid)["records"]
        self.assertEqual(len(rows),4)
        self.assertEqual(len({x["producer_id"] for x in rows if x["producer"]=="writer"}),2)

if __name__=="__main__":
    unittest.main()
