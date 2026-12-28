import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import dev_edit_local as d
import file_permissions as permissions


class EditTests(unittest.TestCase):
    def setUp(self):
        tmp=permissions.state_root()/"tmp"
        permissions.require_internal(tmp)
        self.box=TemporaryDirectory(prefix="dev-edit-fixture-",dir=tmp)
        self.addCleanup(self.box.cleanup)
        self.root=Path(self.box.name)
        self.a=self.root/"main.py"
        self.a.write_text("value = 1\\n".replace(chr(92)+"n",chr(10)),encoding="utf-8")
    def plan(self,changes):
        return d.propose(d.scan(self.root),json.dumps({"changes":changes}))
    def test_read_only_preview_and_exact_update(self):
        snap=d.scan(self.root)
        self.assertEqual([f.relative for f in snap.files],["main.py"])
        plan=d.propose(snap,json.dumps({"changes":[{"path":"main.py","content":"value = 2"}]}))
        preview=d.preview(plan)
        self.assertIn("-value = 1",preview);self.assertIn("+value = 2",preview)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
        intents=d.intents(plan)
        self.assertEqual(len(intents),1);self.assertEqual(intents[0].operation,"modify")
        with self.assertRaises(permissions.FilePermissionError):d.apply(plan)
        grant=permissions.grant_after_confirmation(intents)
        with permissions.using(grant):result=d.apply(plan)
        self.assertTrue(result["verified"],result)
        self.assertEqual(self.a.read_text(),"value = 2")
    def test_scan_ignores_hidden_sensitive_build_links(self):
        (self.root/".secret.py").write_text("private")
        (self.root/"credentials.py").write_text("private")
        (self.root/"api.py").write_text('api_key = "synthetic-not-real"')
        (self.root/"node_modules").mkdir();(self.root/"node_modules"/"main.py").write_text("dependency")
        (self.root/"build").mkdir();(self.root/"build"/"other.py").write_text("build")
        (self.root/"test.c").write_text("int x=1;")
        link=self.root/"alias.py"
        os.link(self.a,link) # both original and alias are rejected by nlink
        try:
            snap=d.scan(self.root)
            self.assertEqual([f.relative for f in snap.files],["test.c"])
            self.assertGreaterEqual(snap.skipped,6)
            self.assertNotIn("synthetic-not-real",str(d.model_context(snap)))
        finally:link.unlink()
    def test_single_file_cannot_create_or_edit_sibling(self):
        (self.root/"sibling.py").write_text("x=1")
        snap=d.scan(self.a)
        for rel in ("sibling.py","new.py"):
            with self.assertRaises(d.EditBlocked):
                d.propose(snap,json.dumps({"changes":[{"path":rel,"content":"x=2"}]}))
    def test_bad_paths_and_build_files(self):
        for rel in ("../outside.py","C:/other.py","a:stream.py","node_modules/a.py",".hidden.py",
                    "secret.py","a\\\\b.py","setup.py","package.json","CMakeLists.txt","new/absent.py","aux.py"):
            with self.subTest(rel=rel),self.assertRaises((d.EditBlocked,permissions.FilePermissionError)):
                self.plan([{"path":rel,"content":"x=2"}])
    def test_python_static_and_c_lexical_precheck(self):
        with self.assertRaises(SyntaxError):self.plan([{"path":"main.py","content":"return 2"}])
        (self.root/"motor.c").write_text("int speed = 10;")
        plan=self.plan([{"path":"motor.c","content":'int speed=20; /* comment } */ const char *s="{";'}])
        self.assertIn("not compiled",d.preview(plan))
        with permissions.using(permissions.grant_after_confirmation(d.intents(plan))):
            self.assertTrue(d.apply(plan)["verified"])
        self.assertIn("speed=20",(self.root/"motor.c").read_text())
        with self.assertRaises(d.EditBlocked):
            self.plan([{"path":"motor.c","content":"void update() { int x=1;"}])
    def test_create_exclusive_and_exact_grant(self):
        plan=self.plan([{"path":"new.py","content":"result = 7"}])
        target=self.root/"new.py"
        self.assertFalse(target.exists())
        with permissions.using(permissions.grant_after_confirmation(d.intents(plan))):
            result=d.apply(plan)
        self.assertTrue(result["verified"])
        self.assertEqual(target.read_text(),"result = 7")
        with self.assertRaises(d.EditBlocked):d.intents(plan)
    def test_drift_prevents_any_change(self):
        other=self.root/"other.py";other.write_text("x=1")
        plan=self.plan([{"path":"main.py","content":"value=2"},{"path":"other.py","content":"x=2"}])
        grant=permissions.grant_after_confirmation(d.intents(plan))
        other.write_text("x=9")
        with permissions.using(grant),self.assertRaises(d.EditBlocked):d.apply(plan)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
        self.assertEqual(other.read_text(),"x=9")
    def test_cancel_after_first_applied_rolls_back(self):
        other=self.root/"other.py";other.write_text("x=1")
        plan=self.plan([{"path":"main.py","content":"value=2"},{"path":"other.py","content":"x=2"}])
        writes=[];original=d._write_and_verify
        def update(f,data):original(f,data);writes.append(True)
        with permissions.using(permissions.grant_after_confirmation(d.intents(plan))),patch.object(d,"_write_and_verify",side_effect=update):
            result=d.apply(plan,cancelled=lambda:len(writes)>0)
        self.assertFalse(result["verified"],result)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
        self.assertEqual(other.read_text(),"x=1")
    def test_cancel_created_file_removes_only_own_new_handle(self):
        plan=self.plan([{"path":"new.py","content":"x=2"},{"path":"main.py","content":"value=2"}])
        writes=[];original=d._write_and_verify
        def update(f,data):original(f,data);writes.append(True)
        with permissions.using(permissions.grant_after_confirmation(d.intents(plan))),patch.object(d,"_write_and_verify",side_effect=update):
            result=d.apply(plan,cancelled=lambda:len(writes)>0)
        self.assertFalse(result["verified"],result)
        self.assertFalse((self.root/"new.py").exists(),result)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
    def test_unmodified_dependency_drift_blocks_before_any_write(self):
        other=self.root/"dependency.py";other.write_text("x=1")
        plan=self.plan([{"path":"main.py","content":"value=2"}])
        grant=permissions.grant_after_confirmation(d.intents(plan))
        other.write_text("x=999")
        with permissions.using(grant),self.assertRaises(d.EditBlocked):
            d.apply(plan)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
    def test_new_unobserved_source_blocks_approved_manifest(self):
        plan=self.plan([{"path":"main.py","content":"value=2"}])
        grant=permissions.grant_after_confirmation(d.intents(plan))
        (self.root/"another.py").write_text("x=3")
        with permissions.using(grant),self.assertRaises(d.EditBlocked):d.apply(plan)
        self.assertEqual(self.a.read_text(),"value = 1"+chr(10))
    def test_unmodified_dependency_is_locked_during_write(self):
        other=self.root/"dependency.py";other.write_text("x=1")
        plan=self.plan([{"path":"main.py","content":"value=2"}])
        seen=[]
        def progress(_):
            with self.assertRaises(OSError):other.write_text("raced")
            seen.append(True)
        with permissions.using(permissions.grant_after_confirmation(d.intents(plan))):
            result=d.apply(plan,progress=progress)
        self.assertTrue(result["verified"],result);self.assertTrue(seen)
        self.assertEqual(other.read_text(),"x=1")
    def test_no_changes_and_truncated_scope(self):
        plan=self.plan([])
        self.assertEqual(d.intents(plan),())
        self.assertFalse(d.apply(plan)["verified"])
        (self.root/"huge.py").write_text("x"*13000)
        snap=d.scan(self.root)
        self.assertTrue(snap.truncated)
        with self.assertRaises(d.EditBlocked):
            d.propose(snap,json.dumps({"changes":[{"path":"main.py","content":"x=3"}]}))

if __name__=="__main__":unittest.main()
