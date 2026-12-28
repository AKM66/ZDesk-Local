import ctypes
import unittest

import input_controls as controls


class FakeDriver:
    def __init__(self):
        self.events = []
        self.cursor = (0, 0)
        self.down = set()
        self.on_event = lambda event: None

    def event(self, event):
        self.events.append(event)
        self.on_event(event)

    def move_to(self, x, y):
        self.cursor = (x, y)
        self.event(("move", x, y))

    def position(self):
        return self.cursor

    def is_key_down(self, vk):
        return vk in self.down

    def button_down(self, button):
        self.down.add(1 if button == "left" else 2)
        self.event(("button_down", button))

    def button_up(self, button):
        self.down.discard(1 if button == "left" else 2)
        self.event(("button_up", button))

    def wheel(self, amount):
        self.event(("wheel", amount))

    def key_down(self, vk):
        self.down.add(vk)
        self.event(("key_down", vk))

    def key_up(self, vk):
        self.down.discard(vk)
        self.event(("key_up", vk))

    def unicode_unit(self, unit, up=False):
        self.event(("unicode_up" if up else "unicode_down", unit))


class InputControlsTests(unittest.TestCase):
    def setUp(self):
        self.driver = FakeDriver()
        self.active = True
        self.size = (800, 600)
        self.location_ok = lambda x, y: 50 <= x < 750 and 50 <= y < 550
        self.sleep_calls = []

    def run_action(self, action):
        return controls.perform(action, self.size, lambda: self.active,
                                self.location_ok, driver=self.driver,
                                sleep=self.sleep_calls.append)

    def test_move_no_click(self):
        self.run_action({"action": "move", "x": 100, "y": 90})
        self.assertEqual(self.driver.events, [("move", 100, 90)])

    def test_click_and_double_click(self):
        self.run_action({"action": "double_click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events, [
            ("move", 100, 90), ("button_down", "left"), ("button_up", "left"),
            ("button_down", "left"), ("button_up", "left")])
        self.assertAlmostEqual(sum(self.sleep_calls), .09)
        self.assertEqual(self.driver.down, set())

    def test_right_click(self):
        self.run_action({"action": "right_click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events[-2:], [
            ("button_down", "right"), ("button_up", "right")])

    def test_scroll_is_bounded_signed(self):
        self.run_action({"action": "scroll", "x": 100, "y": 90, "amount": -480})
        self.assertEqual(self.driver.events[-1], ("wheel", -480))
        for amount in (-1201, 1201, 0, True, 1.5):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.run_action({"action": "scroll", "x": 100, "y": 90, "amount": amount})

    def test_drag_releases(self):
        self.run_action({"action": "drag", "x": 100, "y": 90, "to_x": 400,
                         "to_y": 300, "duration_ms": 350})
        self.assertEqual(self.driver.events[1], ("button_down", "left"))
        self.assertEqual(self.driver.events[-2], ("move", 400, 300))
        self.assertEqual(self.driver.events[-1], ("button_up", "left"))
        self.assertEqual(self.driver.down, set())
        self.assertAlmostEqual(sum(self.sleep_calls), .35)
        self.assertTrue(all(self.location_ok(*e[1:]) for e in self.driver.events
                            if e[0] == "move"))

    def test_drag_path_must_stay_inside_verified_target(self):
        self.location_ok = lambda x, y: x < 195 or x > 255
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "drag", "x": 100, "y": 90,
                             "to_x": 400, "to_y": 300, "duration_ms": 350})
        self.assertEqual(self.driver.events, [])

    def test_drag_cancel_releases_without_new_motion(self):
        self.driver.on_event = lambda event: setattr(self, "active", False) if (
            event[0] == "move" and event[1] != 100) else None
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "drag", "x": 100, "y": 90,
                             "to_x": 400, "to_y": 300, "duration_ms": 350})
        self.assertEqual(self.driver.events[-1], ("button_up", "left"))
        self.assertNotIn(("move", 400, 300), self.driver.events)
        self.assertEqual(self.driver.down, set())

    def test_drag_position_driver_exception_still_releases(self):
        original = self.driver.move_to
        def fail_after_start(x,y):
            if x != 100:
                raise OSError("cursor operation failed")
            original(x,y)
        self.driver.move_to = fail_after_start
        with self.assertRaises(OSError):
            self.run_action({"action":"drag","x":100,"y":90,"to_x":400,
                             "to_y":300,"duration_ms":350})
        self.assertEqual(self.driver.events[-1], ("button_up","left"))
        self.assertEqual(self.driver.down, set())

    def test_double_click_stops_before_second_click(self):
        self.driver.on_event = lambda event: setattr(self, "active", False) if (
            event == ("button_up", "left")) else None
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "double_click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events.count(("button_down", "left")), 1)
        self.assertEqual(self.driver.down, set())

    def test_click_rechecks_point_after_move(self):
        self.driver.on_event = lambda event: setattr(self, "location_ok", lambda x,y: False)
        # Capture a dynamically evaluated guard because the function object passed in
        # to the dispatcher itself must remain callable throughout the action.
        with self.assertRaises(controls.InputStopped):
            controls.perform({"action": "click", "x": 100, "y": 90}, self.size,
                             lambda: self.active, lambda x,y: self.location_ok(x,y),
                             driver=self.driver)
        self.assertEqual(self.driver.events, [("move", 100, 90)])

    def test_cursor_interference_stops_click(self):
        self.driver.on_event = lambda e: setattr(self.driver, "cursor", (700,500))
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events, [("move", 100, 90)])

    def test_key_tap_chord_and_release_order(self):
        self.run_action({"action": "key_tap", "keys": ["ctrl", "f"]})
        self.assertEqual(self.driver.events,
                         [("key_down", 17), ("key_down", 70), ("key_up", 70), ("key_up", 17)])
        self.assertEqual(self.driver.down, set())

    def test_key_hold_interrupted_releases(self):
        def cancel_sleep(seconds):
            self.sleep_calls.append(seconds)
            self.active = False
        with self.assertRaises(controls.InputStopped):
            controls.perform({"action": "key_hold", "keys": ["right"], "duration_ms": 500},
                             self.size, lambda: self.active, self.location_ok,
                             driver=self.driver, sleep=cancel_sleep)
        self.assertEqual(self.driver.events, [("key_down", 39), ("key_up", 39)])
        self.assertLess(sum(self.sleep_calls), .5)
        self.assertEqual(self.driver.down, set())

    def test_combo_cancel_releases_first_key_only(self):
        self.driver.on_event = lambda e: setattr(self, "active", False) if (
            e == ("key_down", 17)) else None
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "key_tap", "keys": ["ctrl", "f"]})
        self.assertEqual(self.driver.events, [("key_down", 17), ("key_up", 17)])
        self.assertEqual(self.driver.down, set())

    def test_reject_manual_button_or_modifier(self):
        self.driver.down.add(17)
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events, [])
        self.assertEqual(self.driver.down, {17})

    def test_reject_unapproved_chords_hold_and_stop_key(self):
        for a in (
            {"action":"key_tap","keys":["alt","f4"]},
            {"action":"key_tap","keys":["win","r"]},
            {"action":"key_tap","keys":["ctrl","v"]},
            {"action":"key_tap","keys":["f8"]},
            {"action":"key_hold","keys":["ctrl","a"],"duration_ms":500},
            {"action":"key_hold","keys":["a"],"duration_ms":1001},
            {"action":"key_hold","keys":["enter"],"duration_ms":150},
        ):
            with self.subTest(action=a), self.assertRaises(ValueError):
                self.run_action(a)
        self.assertEqual(self.driver.events, [])

    def test_invalid_coordinates_and_inactive_guard_never_dispatch(self):
        for a in (
            {"action":"move","x":-1,"y":90},
            {"action":"click","x":800,"y":90},
            {"action":"click","x":True,"y":90},
            {"action":"drag","x":100,"y":90,"to_x":400,"to_y":601},
            {"action":"drag","x":100,"y":90,"to_x":400,"to_y":300,"duration_ms":1501},
        ):
            with self.subTest(action=a), self.assertRaises(ValueError):
                self.run_action(a)
        self.active = False
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action": "click", "x": 100, "y": 90})
        self.assertEqual(self.driver.events, [])

    def test_type_unicode_with_surrogate_and_linebreak(self):
        self.run_action({"action": "type", "text": "A\u4e2d\U0001f600\r\n"})
        self.assertEqual(self.driver.events, [
            ("unicode_down",ord("A")),("unicode_up",ord("A")),
            ("unicode_down",0x4e2d),("unicode_up",0x4e2d),
            ("unicode_down",0xd83d),("unicode_up",0xd83d),
            ("unicode_down",0xde00),("unicode_up",0xde00),
            ("key_down",13),("key_up",13)])
    def test_type_stops_on_focus_loss_and_releases(self):
        self.driver.on_event=lambda e:setattr(self,"active",False) if e[0]=="unicode_down" else None
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action":"type","text":"ABC"})
        self.assertEqual(self.driver.events,[("unicode_down",65),("unicode_up",65)])
    def test_type_rejects_physical_modifier_and_bad_text(self):
        for value in ("", "\x00", "\ud800", "x"*1001):
            with self.subTest(value=repr(value)),self.assertRaises(ValueError):
                self.run_action({"action":"type","text":value})
        self.driver.down.add(17)
        with self.assertRaises(controls.InputStopped):
            self.run_action({"action":"type","text":"abc"})
        self.assertEqual(self.driver.events,[])

    def test_browser_shortcut_requires_exact_command_and_guard(self):
        controls.perform_browser_key("previous_tab",lambda:True,
                                     driver=self.driver,sleep=self.sleep_calls.append)
        self.assertEqual(self.driver.events,[("key_down",17),("key_down",16),("key_down",9),
                                             ("key_up",9),("key_up",16),("key_up",17)])
        self.driver.events.clear()
        with self.assertRaises(ValueError):controls.perform_browser_key("alt_f4",lambda:True,driver=self.driver)
        with self.assertRaises(controls.InputStopped):controls.perform_browser_key("new_tab",lambda:False,driver=self.driver)
        self.assertEqual(self.driver.events,[])
    def test_foreground_request_once_waits_and_never_steals_from_other_window(self):
        state={"now":0.0,"window":7};requests=[]
        def sleep(dt):
            state["now"]+=dt
            if state["now"]>=.12:state["window"]=11
        controls.request_foreground(11,is_same_target=lambda:True,
            get_foreground=lambda:state["window"],request=requests.append,allowed_previous={7},
            clock=lambda:state["now"],sleep=sleep)
        self.assertEqual(requests,[11])
        state["window"]=99;requests.clear()
        with self.assertRaises(controls.InputStopped):
            controls.request_foreground(11,is_same_target=lambda:True,
                get_foreground=lambda:state["window"],request=requests.append,allowed_previous={7},
                clock=lambda:state["now"],sleep=sleep)
        self.assertEqual(requests,[])
    def test_foreground_request_stops_if_identity_changes_or_no_focus(self):
        state={"now":0.0,"valid":True}
        def sleep(dt):state["now"]+=dt
        with self.assertRaises(controls.InputStopped):
            controls.request_foreground(99,is_same_target=lambda:state["valid"],
                get_foreground=lambda:1,request=lambda h:None,allowed_previous={1},
                timeout=.12,clock=lambda:state["now"],sleep=sleep)
        state["valid"]=False
        with self.assertRaises(controls.InputStopped):
            controls.request_foreground(99,is_same_target=lambda:state["valid"],
                get_foreground=lambda:99,request=lambda h:None,allowed_previous={1})

    def test_virtual_desktop_absolute_mapping_roundtrips_exact_pixels(self):
        for origin,extent in ((0,1920),(-1280,3840),(-1920,4480),(0,1),(0,32768)):
            for coordinate in (origin,origin+extent//2,origin+extent-1):
                normalized=controls.normalized_absolute(coordinate,origin,extent)
                self.assertTrue(0<=normalized<=65535)
                self.assertEqual(origin+(normalized*extent)//65536,coordinate)
        for coordinate in (-1281,2560):
            with self.assertRaises(ValueError):controls.normalized_absolute(coordinate,-1280,3840)
        with self.assertRaises(ValueError):controls.normalized_absolute(0,0,0)

    def test_windows_driver_move_uses_injected_absolute_virtual_desktop_flags(self):
        from types import SimpleNamespace
        driver=controls.WindowsDriver.__new__(controls.WindowsDriver)
        metrics={76:-1280,77:-100,78:3840,79:1540}
        driver.user=SimpleNamespace(GetSystemMetrics=metrics.__getitem__)
        events=[]
        driver._send=lambda event:events.append(
            (event.type,event.u.mi.dx,event.u.mi.dy,event.u.mi.dwFlags,event.u.mi.mouseData))
        driver.move_to(100,50)
        self.assertEqual(len(events),1)
        kind,dx,dy,flags,data=events[0]
        self.assertEqual(kind,0);self.assertEqual(flags,0x0001|0x4000|0x8000)
        self.assertEqual(data,0)
        self.assertEqual((metrics[76]+dx*metrics[78]//65536,
                          metrics[77]+dy*metrics[79]//65536),(100,50))

    def test_deferred_pointer_receipt_no_redispatch_and_no_click_until_exact(self):
        self.driver.deferred_motion=True
        self.driver.move_to=lambda x,y:self.driver.event(("move",x,y))
        def sleep(seconds):
            self.sleep_calls.append(seconds)
            if len(self.sleep_calls)==2:self.driver.cursor=(100,90)
        controls.perform({"action":"click","x":100,"y":90},self.size,
                         lambda:self.active,self.location_ok,driver=self.driver,sleep=sleep)
        self.assertEqual(self.driver.events,[("move",100,90),("button_down","left"),("button_up","left")])
        self.assertEqual(len(self.sleep_calls),2)

    def test_deferred_pointer_version_change_stops_before_click(self):
        self.driver.deferred_motion=True
        self.driver.move_to=lambda x,y:self.driver.event(("move",x,y))
        def sleep(seconds):self.active=False
        with self.assertRaises(controls.InputStopped):
            controls.perform({"action":"click","x":100,"y":90},self.size,
                             lambda:self.active,self.location_ok,driver=self.driver,sleep=sleep)
        self.assertEqual(self.driver.events,[("move",100,90)])
        self.assertFalse(self.driver.down)

    def test_native_input_layout_windows(self):
        import os
        if os.name != "nt":
            self.skipTest("native input structure checked on Windows")
        self.assertEqual(ctypes.sizeof(controls.INPUT), 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


if __name__ == "__main__":
    unittest.main()
