"""Run inside the built image. All data lives under a new temporary path."""
import io
import os
import tempfile
import unittest
from pathlib import Path

class VaultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["DB_PATH"] = str(Path(cls.tmp.name)/"test.db")
        os.environ["DB_KEY_PATH"] = str(Path(cls.tmp.name)/"test.key")
        os.environ.pop("VAULT_KEY", None)
        import app
        cls.vault = app

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_workflow(self):
        app = self.vault.app
        app.testing = True
        owner = app.test_client()
        viewer = app.test_client()
        credentials = dict(username="writer", password="only synthetic data")
        self.assertEqual(viewer.get("/api/projects").status_code,401)
        self.assertEqual(owner.post("/api/setup",json=credentials).status_code,200)
        self.assertEqual(owner.post("/api/setup",json=credentials).status_code,409)
        reader = dict(username="reader",password="reader test password")
        uid = owner.post("/api/users",json=reader).json["id"]
        viewer.post("/api/login",json=reader)
        project = owner.post("/api/projects",json={"name":"Ferry at Dawn"}).json["id"]
        url = "/api/projects/"+project
        self.assertEqual(viewer.get(url+"/digest").status_code,403)
        owner.put("/api/users/"+uid+"/perms",json={"perms":[dict(project_id=project,level="view")]})
        for text,scope in [("Return by dawn","shared"),("Unreleased chapter","private")]:
            owner.post(url+"/elements",json=dict(name=text,kind="plot",visibility=scope,status="canonical"))
        self.assertEqual(viewer.post(url+"/elements",json={"name":"Note"}).status_code,403)
        body = dict(name="Mystery",prompt="Follow the lighthouse keeper")
        self.assertEqual(owner.post("/api/presets",json=body).status_code,200)
        self.assertEqual(owner.post("/api/presets",json=body).status_code,409)
        preset = owner.get("/api/presets").json[0]
        self.assertEqual(viewer.get("/api/presets").json,[])
        self.assertEqual(viewer.put(url+"/preset",json=preset).status_code,403)
        self.assertEqual(owner.put(url+"/preset",json=preset).status_code,200)
        digest = viewer.get(url+"/digest").text
        self.assertIn("Follow the lighthouse keeper",digest)
        self.assertIn("Return by dawn",digest)
        self.assertNotIn("Unreleased chapter",digest)
        self.assertNotIn("Unreleased chapter",viewer.get(url+"/export").text)
        endpoint = "/api/presets/"+preset["id"]
        self.assertEqual(viewer.delete(endpoint,json=preset).status_code,409)
        self.assertEqual(owner.delete(endpoint,json=preset).status_code,200)
        self.assertIn("Follow the lighthouse keeper",viewer.get(url+"/digest").text)
        self.assertNotIn(b"Ferry at Dawn",Path(os.environ["DB_PATH"]).read_bytes())
        password = "unique example password"
        self.assertEqual(viewer.post("/api/backup",json={"password":password}).status_code,403)
        self.assertEqual(owner.post("/api/backup",json={"password":"short"}).status_code,400)
        backup = owner.post("/api/backup",json={"password":password})
        self.assertEqual(backup.status_code,200)
        self.assertNotIn(b"Ferry at Dawn",backup.data)
        def restore(pw):
            return owner.post("/api/import",data=dict(password=pw,file=(io.BytesIO(backup.data),"backup.db")))
        self.assertEqual(restore("wrong password").status_code,400)
        self.assertIn("Return by dawn",viewer.get(url+"/digest").text)
        owner.delete(url)
        self.assertEqual(owner.get("/api/projects").json,[])
        self.assertEqual(restore(password).status_code,200)
        self.assertEqual(viewer.get(url+"/digest").status_code,401)
        self.assertEqual(owner.post("/api/login",json=credentials).status_code,200)
        self.assertIn("Unreleased chapter",owner.get(url+"/digest").text)
        self.assertEqual(owner.put(url+"/preset",json={"id":None}).json["preset"],None)

        viewer.post("/api/login",json=reader)
        layout = owner.get(url+"/layout").json
        self.assertEqual(viewer.put(url+"/layout",json=layout).status_code,403)
        icon = dict(name="Code Vault",icon="code")
        self.assertEqual(viewer.put("/api/branding",json=icon).status_code,403)
        self.assertEqual(owner.put("/api/branding",json={"name":"Demo","icon":"javascript:bad"}).status_code,400)
        self.assertEqual(owner.put("/api/branding",json=icon).status_code,200)
        self.assertEqual(app.test_client().get("/api/bootstrap").json["brand"],icon)
        field = "x1234567890abcdef"
        layout["fields"].append(dict(id=field,label="Ticket",type="text"))
        layout["types"][0]["label"] = "Component"
        layout = owner.put(url+"/layout",json=layout).json
        self.assertEqual(layout["revision"],1)
        element = dict(name="Navigation",kind="character",custom_values={field:"WEB-44"})
        eid = owner.post(url+"/elements",json=element).json["id"]
        element["visibility"] = "private"
        element["custom_values"] = {field:"internal-only"}
        self.assertEqual(owner.post(url+"/elements",json=element).status_code,201)
        self.assertEqual(viewer.get(url+"/elements?q=internal-only").json,[])
        self.assertNotIn("internal-only",viewer.get(url+"/export").text)
        self.assertNotIn("internal-only",viewer.get(url+"/digest").text)
        self.assertEqual(viewer.put("/api/elements/"+eid,json=element).status_code,403)
        self.assertEqual(owner.put("/api/elements/"+eid,json={"custom_values":{"invalid":"bad"}}).status_code,400)
        layout["fields"][0].update(label="Issue ID",type="multiline")
        changed = owner.put(url+"/layout",json=layout).json
        self.assertEqual(owner.put(url+"/layout",json=layout).status_code,409)
        digest = viewer.get(url+"/digest").text
        for value in ("Issue ID","Component","WEB-44"):
            self.assertIn(value,digest)
        self.assertEqual(viewer.get(url+"/elements?q=web-44").json[0]["id"],eid)
        self.assertEqual(viewer.get(url+"/export").json["layout"],changed)
        changed["fields"] = []
        changed["types"].pop(0)
        self.assertEqual(owner.put(url+"/layout",json=changed).status_code,409)
        changed["confirmRemoval"] = True
        self.assertEqual(owner.put(url+"/layout",json=changed).status_code,200)
        self.assertEqual(owner.get(url+"/elements?q=WEB-44").json,[])
        self.assertEqual(owner.get(url+"/elements?q=internal-only").json,[])
        self.assertEqual(viewer.get(url+"/elements?q=Navigation").json[0]["kind"],"other")
        self.assertIn("Unreleased chapter",owner.get(url+"/digest").text)


        current = owner.get(url+"/layout").json
        current["removed"] = ["body","tags","status"]
        self.assertEqual(owner.put(url+"/layout",json=current).status_code,409)
        current["confirmRemoval"] = True
        self.assertEqual(owner.put(url+"/layout",json=current).status_code,200)
        self.assertEqual(owner.put("/api/elements/"+eid,json={"body":"stale text"}).status_code,400)
        self.assertNotIn("canonical", viewer.get(url+"/digest").text)

if __name__ == "__main__":
    unittest.main()
