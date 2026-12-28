import json,tempfile,unittest,subprocess,sys
from pathlib import Path
from unittest.mock import Mock,patch
from dataclasses import replace
import durable_resume_local as durable
import cross_app_local as cross
import office_local as office
import file_permissions as perm

PAGE={"url":"https://example.org/guide","title":"Fixture","text":"This synthetic public-document fixture contains enough real test text. No network request is made."}

class DurableResumeTests(unittest.TestCase):
    def setUp(self):
        self.fixture=tempfile.TemporaryDirectory(dir=perm.state_root()/"tmp",prefix="durable-resume-qa-")
        self.addCleanup(self.fixture.cleanup)
        self.root=Path(self.fixture.name)
        self.now=1000000000
        self.store=durable.Store(self.root,clock=lambda:self.now)
        self.strict=perm.strict_tests();self.strict.__enter__()
        self.addCleanup(self.strict.__exit__,None,None,None)

    def build(self,failed=("wps","explorer"),page=PAGE,filename="report.docx"):
        out=self.root/filename
        goal=f'打开浏览器搜索STM32资料，然后整理成报告，保存到 "{out}"，在WPS中打开报告，最后在文件管理器中定位该文件'
        plan=cross.compile_request(goal)
        self.assertIsNotNone(plan)
        def show(kind,target,cancelled):
            return {"verified":kind not in failed,"message":"fixture receipt","target":target}
        with perm.using(perm.grant_after_confirmation([perm.intent(out)])):
            first=cross.run(plan,lambda *a:json.dumps({"text":"SYNTHETIC_PRIVATE_MODEL_DATA","sources":["s1"]}),show,researcher=lambda *_:[page])
        self.assertEqual(first.outcome,"unverified",first.message)
        self.assertIsNotNone(first.checkpoint,first.message)
        return out,first.checkpoint

    def test_export_restart_only_pending_and_no_duplicate_ram(self):
        out,token=self.build(("wps",))
        original=out.read_bytes()
        self.assertTrue(self.store.save(token))
        self.assertFalse(self.store.save(token))
        self.assertEqual(cross.resume(token,Mock()).outcome,"blocked")
        raw=self.store.slot.read_text("utf-8")
        self.assertNotIn("SYNTHETIC_PRIVATE_MODEL_DATA",raw)
        self.assertNotIn("搜索STM32",raw)
        self.assertNotIn("trace",raw)
        self.assertNotIn("signature",raw)
        data=json.loads(raw)["data"]
        self.assertEqual(set(data),{"version","created","expires","attempts","nonce","artifact","pending"})
        self.assertEqual(data["pending"],[["wps",str(out)]])
        # Simulate restart: fresh store, no reliance on process HMAC registry.
        reopened=durable.Store(self.root,clock=lambda:self.now)
        self.assertTrue(reopened.has_pending())
        stamp=self.store.slot.stat().st_mtime_ns
        self.assertIn(str(out),reopened.describe())
        self.assertIn("WPS",reopened.describe())
        self.assertEqual(stamp,self.store.slot.stat().st_mtime_ns)
        show=Mock(side_effect=lambda k,t,c:{"verified":True,"message":"verified fixture","target":t})
        with patch.object(office,"write_new",side_effect=AssertionError("must never write user file")),patch.object(cross.public_web,"fetch",side_effect=AssertionError("must never fetch")):
            result=reopened.resume(show)
        self.assertTrue(result.completed,result.message)
        self.assertIsNone(result.checkpoint);show.assert_called_once()
        self.assertEqual(show.call_args.args[0:2],("wps",str(out)))
        self.assertEqual(original,out.read_bytes())
        self.assertFalse(reopened.has_pending())
        self.assertEqual(reopened.resume(show).outcome,"blocked")
        self.assertEqual(show.call_count,1)

    def test_real_fresh_python_process_can_consume_once(self):
        out,token=self.build(("wps",))
        self.assertTrue(self.store.save(token))
        source=(
            "import durable_resume_local as d, cross_app_local as c, sys, json;"
            "assert not c._RESUME_LIVE;"
            "s=d.Store(sys.argv[1],clock=lambda:int(sys.argv[2]));"
            "r=s.resume(lambda k,t,c:{'verified':True,'message':'fixture','target':t});"
            "print(json.dumps({'completed':r.completed,'trace':r.trace,'pending':s.has_pending()}))"
        )
        result=subprocess.run([sys.executable,"-B","-c",source,str(self.root),str(self.now)],
                              cwd=str(Path(__file__).resolve().parent),capture_output=True,text=True,timeout=20)
        self.assertEqual(result.returncode,0,result.stderr)
        report=json.loads(result.stdout)
        self.assertTrue(report["completed"])
        self.assertEqual(report["trace"][0][1],"show_wps")
        self.assertFalse(report["pending"])
        self.assertFalse(self.store.has_pending())
        self.assertTrue(out.is_file())

    def test_partial_resume_and_explicit_retry_only_missing(self):
        out,token=self.build()
        self.assertTrue(self.store.save(token))
        show=Mock(side_effect=lambda k,t,c:{"verified":k=="explorer","message":"fixture","target":t})
        self.assertEqual(self.store.resume(show).outcome,"unverified")
        self.assertEqual([c.args[0] for c in show.call_args_list],["wps","explorer"])
        self.assertTrue(self.store.has_pending())
        self.assertIn("WPS",self.store.describe())
        self.assertNotIn("资源管理器",self.store.describe())
        show.reset_mock();show.side_effect=lambda k,t,c:{"verified":True,"message":"fixture verified","target":t}
        self.assertTrue(self.store.resume(show).completed)
        show.assert_called_once();self.assertEqual(show.call_args.args[0],"wps")

    def test_copied_slot_and_tampering_rejected(self):
        out,token=self.build(("wps",))
        self.assertTrue(self.store.save(token))
        authentic=self.store.slot.read_bytes()
        changed=json.loads(authentic)
        changed["data"]["pending"][0][0]="delete"
        self.store.slot.write_text(json.dumps(changed),"utf-8")
        show=Mock()
        self.assertFalse(self.store.has_pending())
        self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()
        self.store.slot.write_bytes(authentic)
        self.assertTrue(self.store.resume(lambda k,t,c:{"verified":True,"message":"fixture","target":t}).completed)
        self.store.slot.write_bytes(authentic) # replay old authentic payload after consume
        self.assertFalse(self.store.has_pending())
        self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()

    def test_expired_and_changed_artifact(self):
        out,token=self.build(("wps",))
        self.assertTrue(self.store.save(token))
        self.now+=durable.TTL
        self.assertFalse(self.store.has_pending())
        show=Mock();self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()
        self.now-=durable.TTL
        # Changed bytes/identity must block and never dispatch.
        out.write_bytes(out.read_bytes()+b"tamper")
        self.assertNotIn(str(out),self.store.describe())
        self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()
        self.assertFalse(self.store.has_pending())

    def test_cancel_clear_and_query_privacy(self):
        absent=durable.Store(self.root/"absent")
        self.assertFalse(absent.has_pending());self.assertNotIn("已核验文件",absent.describe())
        self.assertFalse((self.root/"absent").exists())
        out,token=self.build(("browser","wps"),dict(PAGE,url=PAGE["url"]+"?search=private"))
        self.assertFalse(self.store.save(token)) # sensitive/unknown query not persisted
        self.assertFalse(self.store.has_pending())
        # Saving failure leaves original in-process one-use receipt intact.
        self.assertTrue(cross.resume(token,lambda k,t,c:{"verified":True,"message":"fixture","target":t}).completed)
        out,token=self.build(("wps",),filename="report2.docx")
        self.assertTrue(self.store.save(token))
        show=Mock()
        self.assertEqual(self.store.resume(show,cancelled=lambda:True).outcome,"cancelled")
        self.assertTrue(self.store.has_pending())
        self.assertTrue(self.store.clear());self.assertFalse(self.store.has_pending())
        self.assertTrue(out.is_file())
        self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()

    def test_retry_budget_and_clear_fence(self):
        out,token=self.build(("wps",))
        self.assertTrue(self.store.save(token))
        for _ in range(durable.MAX_ATTEMPTS):
            self.assertEqual(self.store.resume(lambda k,t,c:{"verified":False,"message":"not verified","target":t}).outcome,"unverified")
        self.assertFalse(self.store.has_pending())
        out,token=self.build(("wps",),filename="other.docx")
        self.assertTrue(self.store.save(token))
        def fail_and_clear(kind,target,cancelled):
            self.assertTrue(self.store.clear())
            return {"verified":False,"message":"not verified","target":target}
        self.assertEqual(self.store.resume(fail_and_clear).outcome,"unverified")
        self.assertFalse(self.store.has_pending())

    def test_forged_token_or_corrupted_slot_cannot_export_or_resume(self):
        out,token=self.build(("wps",))
        forged=replace(token,signature="0"*64)
        self.assertFalse(self.store.save(forged))
        self.assertTrue(self.store.save(token))
        self.store.slot.write_bytes(b"{")
        show=Mock()
        self.assertEqual(self.store.resume(show).outcome,"blocked");show.assert_not_called()
        self.assertTrue(self.store.clear())

if __name__=="__main__":unittest.main()
