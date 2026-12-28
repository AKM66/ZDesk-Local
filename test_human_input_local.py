"""Synthetic-only tests. No hooks are installed on the user's desktop."""
import ctypes
from dataclasses import asdict
import os
import threading
import time
import unittest

import human_input_local as h


class FakeClock:
    def __init__(self):self.now=10.0
    def __call__(self):return self.now
    def advance(self,seconds):self.now+=seconds


class FakeHooks:
    def __init__(self,event,fault,clock,*,install_ok=True,stop_ok=True):
        self.event=event;self.fault=fault;self.clock=clock
        self.install_ok=install_ok;self.stop_ok=stop_ok;self.active=False
        self.health=True;self.starts=0;self.stops=0
    def start(self,timeout):
        self.starts+=1;self.active=self.install_ok
        return self.install_ok,"simulated installation failure" if not self.install_ok else ""
    def healthy(self):return self.active and self.health
    def stop(self,timeout):
        self.stops+=1
        if self.stop_ok:self.active=False
        return self.stop_ok


class UserPriorityTests(unittest.TestCase):
    def setUp(self):
        self.clock=FakeClock();self.backends=[]
        self.install_ok=True;self.stop_ok=True
        def factory(*args):
            backend=FakeHooks(*args,install_ok=self.install_ok,stop_ok=self.stop_ok)
            self.backends.append(backend);return backend
        self.monitor=h.HumanInputMonitor(2.5,clock=self.clock,backend_factory=factory)
    def tearDown(self):self.monitor.stop()

    def ready(self):
        self.assertTrue(self.monitor.start())
        self.clock.advance(2.51)
        snap=self.monitor.snapshot()
        self.assertTrue(snap.ready);return snap

    def test_install_requires_initial_quiet_window(self):
        self.assertFalse(self.monitor.snapshot().available)
        self.assertFalse(self.monitor.guard(0))
        self.assertTrue(self.monitor.start())
        first=self.monitor.snapshot();self.assertTrue(first.available)
        self.assertTrue(first.busy);self.assertFalse(first.ready)
        self.assertIsNone(self.monitor.wait_idle(timeout=0))
        self.clock.advance(2.5)
        self.assertTrue(self.monitor.guard(first.version))
        self.assertEqual(self.monitor.wait_idle(timeout=0).version,first.version)

    def test_injected_move_click_unicode_and_injected_f8_do_not_pause(self):
        snap=self.ready()
        for kind,flag in (
            ("mouse",h.LLMHF_INJECTED),
            ("mouse",h.LLMHF_INJECTED|h.LLMHF_LOWER_IL_INJECTED),
            ("mouse",h.LLMHF_LOWER_IL_INJECTED),
            ("keyboard",h.LLKHF_INJECTED),
            ("keyboard",h.LLKHF_INJECTED|0x80|1),
            ("keyboard",h.LLKHF_LOWER_IL_INJECTED)):
            self.assertFalse(self.monitor.record_event(kind,flag,True))
            self.clock.advance(.02)
        now=self.monitor.snapshot()
        self.assertEqual(now.version,snap.version)
        self.assertEqual(now.physical_events,snap.physical_events)
        self.assertFalse(now.stop_requested)
        self.assertTrue(self.monitor.guard(snap.version))
        self.assertGreater(now.idle_seconds,snap.idle_seconds)

    def test_physical_mouse_invalidates_observation_forever(self):
        old=self.ready()
        self.assertTrue(self.monitor.record_event("mouse",0))
        current=self.monitor.snapshot()
        self.assertTrue(current.busy);self.assertGreater(current.version,old.version)
        self.assertEqual(current.physical_events,old.physical_events+1)
        self.assertFalse(self.monitor.guard(old.version))
        self.clock.advance(2.49);self.assertFalse(self.monitor.snapshot().ready)
        self.clock.advance(.02);new=self.monitor.wait_idle(timeout=0)
        self.assertIsNotNone(new);self.assertTrue(new.ready)
        # An idle computer is a new observation boundary, not permission to
        # resume/replay a prior input action.
        self.assertFalse(self.monitor.guard(old.version))
        self.assertTrue(self.monitor.guard(new.version))

    def test_physical_extended_keyboard_key_up_also_restarts_idle(self):
        current=self.ready()
        self.assertTrue(self.monitor.record_event("keyboard",1))
        self.clock.advance(2.4)
        self.assertTrue(self.monitor.record_event("keyboard",0x80))
        self.clock.advance(.2)
        self.assertTrue(self.monitor.snapshot().busy)
        self.assertFalse(self.monitor.guard(current.version))
        self.clock.advance(2.31);self.assertTrue(self.monitor.snapshot().ready)

    def test_physical_f8_is_sticky_until_deliberate_new_task(self):
        old=self.ready()
        self.assertTrue(self.monitor.record_event("keyboard",0,True))
        self.clock.advance(60)
        self.assertTrue(self.monitor.snapshot().stop_requested)
        self.assertFalse(self.monitor.snapshot().ready)
        self.assertIsNone(self.monitor.wait_idle(timeout=0))
        self.monitor.clear_stop()
        self.assertFalse(self.monitor.snapshot().stop_requested)
        self.assertTrue(self.monitor.snapshot().busy)
        self.clock.advance(2.51)
        self.assertFalse(self.monitor.guard(old.version))
        self.assertTrue(self.monitor.snapshot().ready)

    def test_install_failure_and_stop_fail_closed(self):
        self.install_ok=False
        self.assertFalse(self.monitor.start())
        self.clock.advance(100)
        snap=self.monitor.snapshot();self.assertFalse(snap.available)
        self.assertFalse(self.monitor.guard(snap.version))
        self.assertIsNone(self.monitor.wait_idle(timeout=0))
        self.install_ok=True;self.stop_ok=False
        good=self.ready()
        self.assertFalse(self.monitor.stop())
        self.assertFalse(self.monitor.guard(good.version))
        # Cannot install another pair while the old hook owner won't stop.
        self.assertFalse(self.monitor.start())
        self.assertIn("did not stop",self.monitor.snapshot().reason)

    def test_hook_health_fault_never_revives_old_lease(self):
        old=self.ready();backend=self.backends[-1];backend.health=False
        snap=self.monitor.snapshot()
        self.assertFalse(snap.available);self.assertGreater(snap.version,old.version)
        backend.health=True
        self.clock.advance(20)
        self.assertFalse(self.monitor.snapshot().available)
        self.assertFalse(self.monitor.guard(old.version))
        self.assertTrue(self.monitor.start())
        self.clock.advance(2.51)
        self.assertTrue(self.monitor.snapshot().ready)
        self.assertFalse(self.monitor.guard(old.version))
        self.assertEqual(len(self.backends),2)

    def test_fault_callback_and_stop_wake_aggregate_state(self):
        old=self.ready()
        self.backends[-1].fault("synthetic callback failure")
        self.assertFalse(self.monitor.snapshot().available)
        self.assertFalse(self.monitor.guard(old.version))
        self.assertIsNone(self.monitor.wait_idle(timeout=0))
        self.assertTrue(self.monitor.stop())

    def test_wait_cancellation_and_no_raw_event_history(self):
        old=self.ready();self.monitor.record_event("mouse",0)
        self.assertIsNone(self.monitor.wait_idle(cancelled=lambda:True,timeout=1))
        self.clock.advance(3)
        snap=asdict(self.monitor.snapshot())
        self.assertEqual(set(snap),{"available","version","idle_seconds","busy",
                                   "stop_requested","reason","physical_events"})
        self.assertNotEqual(old.version,snap["version"])
        self.assertNotIn("key",snap);self.assertNotIn("position",snap)
        with self.assertRaises(ValueError):self.monitor.record_event("unknown",0)

    def test_waiter_checks_cancellation_and_keeps_bounded_wait(self):
        # A real thread waits on the aggregate fake input condition, not on
        # the user's hardware. Cancellation is polled at <=50 ms.
        self.assertTrue(self.monitor.start())
        cancelled=threading.Event();got=[]
        worker=threading.Thread(target=lambda:got.append(
            self.monitor.wait_idle(cancelled.is_set,timeout=2)))
        worker.start()
        cancelled.set();worker.join(.5)
        self.assertFalse(worker.is_alive());self.assertEqual(got,[None])

    def test_native_structure_layout_without_installing_hooks(self):
        if os.name!="nt":self.skipTest("Windows layout")
        p=ctypes.sizeof(ctypes.c_void_p)
        self.assertEqual(ctypes.sizeof(h._KeyboardLL),24 if p==8 else 20)
        self.assertEqual(ctypes.sizeof(h._MouseLL),32 if p==8 else 24)


if __name__=="__main__":unittest.main()
