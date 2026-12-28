import unittest
from dataclasses import replace
from unittest.mock import patch
import recovery_local as r


def w(hwnd=10,pid=7,root=None,title="Synthetic report - Editor",birth=100,
      executable=r"E:\\TestApp\\editor.exe",window_class="TestEditor",visible=True,root_pid=None):
    return r.WindowIdentity(hwnd,pid,root if root is not None else hwnd,
                            root_pid if root_pid is not None else pid,executable,birth,
                            window_class,title,visible)


class FakeWindows:
    def __init__(self,*windows,fg=10):
        self.items={x.hwnd:x for x in windows}
        self.fg=fg
        self.requests=[]
        self.on_request=lambda _:None
    def snapshot(self,hwnd):return self.items.get(hwnd)
    def exists(self,hwnd):return hwnd in self.items
    def foreground(self):return self.fg
    def sibling_windows(self,pid):return tuple(x for x in self.items.values() if x.pid==pid)
    def request(self,hwnd):
        self.requests.append(hwnd)
        self.on_request(hwnd)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.t=0.0
        self.b=FakeWindows(w())
    def bind(self,**kwargs):
        return r.TargetRecovery.bind(self.b,10,clock=lambda:self.t,wait_seconds=2,**kwargs)
    def test_initial_observe_then_once_per_state(self):
        rec=self.bind()
        self.assertEqual(rec.poll().status,"observe")
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("click-next")
        rec.record_observation(10,"a")
        self.assertEqual(rec.poll().status,"ready")
        rec.mark_attempt("click-next")
        self.assertEqual(rec.poll().status,"observe")
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("click-next")
        rec.record_observation(10,"a")
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("click-next")
        rec.record_observation(10,"b")
        rec.mark_attempt("click-next") # distinct confirmed page; new action, not replay
    def test_bind_requires_exact_foreground_and_root_process(self):
        self.b.fg=20
        with self.assertRaises(r.RecoveryBlocked):self.bind()
        self.b.fg=10;self.b.items[10]=w(root_pid=99)
        with self.assertRaises(r.RecoveryBlocked):self.bind()
    def test_foreground_switch_latches_pause_until_explicit_resume(self):
        rec=self.bind();rec.record_observation(10,"a")
        self.b.fg=99
        self.assertEqual(rec.poll().status,"paused")
        self.assertEqual(rec.request_focus(80).status,"paused")
        self.assertEqual(self.b.requests,[])
        self.b.fg=10
        self.assertEqual(rec.poll().status,"paused")
        rec.resume()
        self.assertEqual(rec.poll().status,"observe")
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("action")
        rec.record_observation(10,"b")
        self.assertEqual(rec.poll().status,"ready")
    def test_loading_wait_is_bounded_and_reobserve_after_success(self):
        rec=self.bind();rec.record_observation(10,"a")
        self.assertEqual(rec.poll(loading=True).status,"wait")
        self.t=1
        self.assertEqual(rec.poll(loading=True).status,"wait")
        self.assertEqual(rec.poll().status,"observe")
        rec.record_observation(10,"b")
        self.assertEqual(rec.poll(loading=True).status,"wait")
        self.t=3.1
        self.assertEqual(rec.poll(loading=True).status,"blocked")
        self.assertEqual(rec.resume().status,"blocked")
    def test_same_hwnd_uses_process_birth_path_and_root_not_title(self):
        rec=self.bind();rec.record_observation(10,"a")
        self.b.items[10]=w(title="changed title")
        self.assertEqual(rec.poll().status,"ready")
        rec.record_observation(10,"b")
        self.assertEqual(rec.identity.title,"changed title")
        self.b.items[10]=w(birth=9999)
        self.assertEqual(rec.poll().status,"blocked")
    def test_live_original_never_switches_to_sibling(self):
        self.b.items[20]=w(hwnd=20)
        rec=self.bind()
        self.b.fg=20
        self.assertEqual(rec.poll().status,"paused")
        self.assertEqual(rec.identity.hwnd,10)
    def test_explicit_rebuild_only_unique_actual_foreground(self):
        rec=self.bind(allow_root_rebuild=True)
        rec.record_observation(10,"a");rec.mark_attempt("click-next")
        del self.b.items[10]
        self.b.items[20]=w(hwnd=20)
        self.b.fg=0
        self.assertEqual(rec.poll().status,"wait")
        self.b.fg=20
        out=rec.poll()
        self.assertEqual((out.status,out.hwnd,out.rebound),("observe",20,True))
        self.assertTrue(out.requires_observation)
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("click-next")
        rec.record_observation(20,"a")
        with self.assertRaises(r.RecoveryBlocked):rec.mark_attempt("click-next")
        rec.record_observation(20,"b");rec.mark_attempt("other")
    def test_root_rebuild_default_off(self):
        rec=self.bind()
        del self.b.items[10];self.b.items[20]=w(hwnd=20);self.b.fg=20
        self.assertEqual(rec.poll().status,"paused")
        self.assertEqual(rec.identity.hwnd,10)
    def test_rebuild_rejects_preexisting_same_title_and_ambiguity(self):
        self.b.items[20]=w(hwnd=20)
        rec=self.bind(allow_root_rebuild=True)
        del self.b.items[10];self.b.fg=20
        self.assertEqual(rec.poll().status,"blocked")
        self.b=FakeWindows(w());rec=self.bind(allow_root_rebuild=True)
        del self.b.items[10];self.b.items[20]=w(hwnd=20);self.b.items[21]=w(hwnd=21)
        self.b.fg=20
        self.assertEqual(rec.poll().status,"blocked")
    def test_rebuild_rejects_process_reuse_and_other_executable_title_class(self):
        for override in ({"birth":200},{"executable":r"F:\\other\\editor.exe"},
                         {"title":"another report"},{"window_class":"NewClass"},{"pid":10},
                         {"visible":False},{"root_pid":9}):
            with self.subTest(override=override):
                self.b=FakeWindows(w());rec=self.bind(allow_root_rebuild=True)
                del self.b.items[10];self.b.items[20]=w(hwnd=20,**override);self.b.fg=20
                self.assertEqual(rec.poll().status,"paused")
                self.assertEqual(rec.identity.hwnd,10)
    def test_owned_window_rebuild_with_live_root(self):
        root=w(hwnd=5,title="Root")
        original=w(hwnd=10,root=5)
        self.b=FakeWindows(root,original)
        rec=self.bind()
        del self.b.items[10];self.b.items[20]=w(hwnd=20,root=5);self.b.fg=20
        out=rec.poll()
        self.assertEqual((out.status,out.hwnd,out.rebound),("observe",20,True))
    def test_focus_request_never_steals_and_one_shot_after_failure(self):
        rec=self.bind();self.b.fg=80
        with patch.object(r.input_controls,"request_foreground",
                          side_effect=r.input_controls.InputStopped("denied")) as req:
            self.assertEqual(rec.request_focus(80).status,"wait")
            self.assertEqual(rec.request_focus(80).status,"wait")
            self.assertEqual(req.call_count,1)
        self.b.fg=99
        self.assertEqual(rec.poll().status,"paused")
        self.assertEqual(rec.request_focus(80).status,"paused")
    def test_focus_request_success_still_needs_new_observation(self):
        rec=self.bind();rec.record_observation(10,"a")
        self.b.fg=80;self.b.on_request=lambda h:setattr(self.b,"fg",h)
        out=rec.request_focus(80)
        self.assertEqual(out.status,"observe")
        self.assertEqual(self.b.requests,[10])
    def test_rebuild_budget_and_cancel(self):
        rec=self.bind(allow_root_rebuild=True,max_rebuilds=1)
        del self.b.items[10];self.b.items[20]=w(hwnd=20);self.b.fg=20
        self.assertTrue(rec.poll().rebound)
        del self.b.items[20];self.b.items[30]=w(hwnd=30);self.b.fg=30
        self.assertEqual(rec.poll().status,"blocked")
        self.b=FakeWindows(w());rec=self.bind()
        self.assertEqual(rec.poll(stopped=lambda:True).status,"blocked")
    def test_record_observation_cannot_accept_wrong_window(self):
        rec=self.bind()
        with self.assertRaises(r.RecoveryBlocked):rec.record_observation(99,"x")
        self.b.fg=99
        with self.assertRaises(r.RecoveryBlocked):rec.record_observation(10,"x")

if __name__=="__main__":unittest.main()
