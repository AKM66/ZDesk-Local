"""Mock-only tests, no native window, SendInput, mouse or keyboard operations."""
import threading
import unittest
from unittest.mock import Mock
import agent_pointer_local as p

class Backend:
    def __init__(self):
        self.commands=[];self.desired=None;self.prepare_count=0
        self.closed=False;self.entered=threading.Event();self.release=threading.Event();self.block=False
    def prepare(self):self.prepare_count+=1
    def submit(self,spec):
        self.commands.append(spec);self.desired=spec
        return len(self.commands)
    def wait(self,ticket,spec):
        if self.block and spec is not None:
            self.entered.set();self.release.wait(2)
        return self.desired==spec and (spec is None or ticket==len(self.commands))
    def close(self):self.closed=True

class PointerTests(unittest.TestCase):
    def test_coordinates_and_styles(self):
        self.assertEqual(p._position(-1200,20,(-1920,0,3840,1440)),(-1215,5))
        self.assertEqual(p._position(0,0,(0,0,1920,1080)),(-15,-15))
        self.assertIsNone(p._position(1920,5,(0,0,1920,1080)))
        self.assertIsNone(p._position(True,0))
        self.assertTrue(p._valid_style(p.REQUIRED_STYLE))
        for flag in (p.WS_EX_NOACTIVATE,p.WS_EX_LAYERED,p.WS_EX_TRANSPARENT,p.WS_EX_TOOLWINDOW):
            self.assertFalse(p._valid_style(p.REQUIRED_STYLE&~flag))
        self.assertEqual(p.HTTRANSPARENT,-1)
        self.assertEqual(p.MA_NOACTIVATE,3)

    def test_hide_suppress_and_destroy(self):
        b=Backend();pointer=p.Pointer(backend=b)
        self.assertTrue(pointer.show(100,200,"click",wait=True))
        self.assertTrue(pointer.hide(wait=True))
        self.assertTrue(pointer.show(50,60,"drag",wait=True))
        self.assertTrue(pointer.suppress(wait=True))
        count=len(b.commands)
        self.assertFalse(pointer.show(1,1,"move"))
        self.assertEqual(len(b.commands),count)
        self.assertTrue(pointer.enable())
        self.assertEqual(b.prepare_count,1)
        self.assertTrue(pointer.show(12,34,"move"))
        pointer.destroy();pointer.destroy()
        self.assertTrue(b.closed)
        self.assertFalse(pointer.enable())
        self.assertFalse(pointer.show(12,34,"move"))

    def test_invalid_coordinates_or_kind_never_submit(self):
        b=Backend();pointer=p.Pointer(backend=b)
        for x,y,k in ((True,1,"move"),(1.2,3,"move"),("3",3,"click"),(3,3,"delete"),
                      (10**30,3,"click"),(2,3,["move"])):
            self.assertFalse(pointer.show(x,y,k))
        self.assertEqual(b.commands,[])

    def test_human_suppression_supersedes_inflight_show(self):
        b=Backend();b.block=True
        pointer=p.Pointer(backend=b);results=[]
        thread=threading.Thread(target=lambda:results.append(pointer.show(6,8,"drag",wait=True)))
        thread.start()
        self.assertTrue(b.entered.wait(1))
        # A human-monitor thread can suppress without waiting for the show.
        self.assertTrue(pointer.suppress(wait=True))
        self.assertFalse(pointer.show(9,10,"drag"))
        b.release.set();thread.join(1)
        self.assertEqual(results,[False])
        self.assertEqual(b.commands,[(6,8,"drag"),None])

    def fake_user(self,styles=p.REQUIRED_STYLE,foreground=(22,22)):
        u=Mock(spec=["GetSystemMetrics","GetForegroundWindow","GetWindowLongW","InvalidateRect",
                     "SetWindowPos","UpdateWindow","IsWindowVisible","ShowWindow"])
        display={76:-1920,77:0,78:3840,79:1440}
        u.GetSystemMetrics.side_effect=lambda i:display[i]
        u.GetForegroundWindow.side_effect=list(foreground)
        u.GetWindowLongW.return_value=styles
        visible=[False]
        def show(*_):
            visible[0]=True;return True
        def hide(*_):
            visible[0]=False;return True
        u.SetWindowPos.side_effect=show;u.ShowWindow.side_effect=hide
        u.IsWindowVisible.side_effect=lambda *_:visible[0]
        return u

    def test_native_dispatch_uses_absolute_target_no_activate_and_hides(self):
        native=p._NativeOverlay();native.hwnd=11;native.user=self.fake_user()
        native.desired=(-100,250,"click");native.sequence=1
        native._apply()
        self.assertTrue(native.visible)
        args=native.user.SetWindowPos.call_args.args
        self.assertEqual(args[2:6],(-115,235,p.SIZE,p.SIZE))
        self.assertTrue(args[6]&p.SWP_NOACTIVATE)
        self.assertTrue(args[6]&p.SWP_SHOWWINDOW)
        native.desired=None;native.sequence=2
        native._apply()
        self.assertFalse(native.visible)
        self.assertTrue(native.success)

    def test_native_no_show_without_styles_or_valid_foreground(self):
        for user in (self.fake_user(styles=p.REQUIRED_STYLE&~p.WS_EX_TRANSPARENT),
                     self.fake_user(foreground=(0,0))):
            n=p._NativeOverlay();n.hwnd=11;n.user=user;n.desired=(15,20,"move");n.sequence=1
            n._apply()
            self.assertFalse(n.visible)
            user.SetWindowPos.assert_not_called()
            user.ShowWindow.assert_called_once_with(11,0)

    def test_foreground_change_immediately_hides_not_restores(self):
        n=p._NativeOverlay();n.hwnd=11;n.user=self.fake_user(foreground=(22,33))
        n.desired=(15,20,"click");n.sequence=1;n._apply()
        self.assertFalse(n.visible)
        n.user.ShowWindow.assert_called_once_with(11,0)
        # Fake user exposes no focus/real input APIs: no restoration or
        # cursor movement could have been attempted.

if __name__=="__main__":unittest.main()
