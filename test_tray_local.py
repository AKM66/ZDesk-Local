import os,queue,time,unittest
from unittest.mock import MagicMock
from zdesk_ui import Overlay
import tray_local

class TrayTests(unittest.TestCase):
    def make_ui(self,ready=False,shortcut=False):
        ui=Overlay.__new__(Overlay);ui.root=MagicMock();ui.app=MagicMock()
        ui.tray_ready=ready;ui.shortcut=shortcut;ui.busy=False
        ui.voice_state="off";ui.user_hidden=False;ui.hide_tip=MagicMock();ui.set_composer_focus=MagicMock()
        return ui
    def test_hide_uses_tray_without_hotkey(self):
        ui=self.make_ui(ready=True,shortcut=False)
        ui.hide()
        ui.root.withdraw.assert_called_once()
        self.assertTrue(ui.user_hidden)
        ui.set_composer_focus.assert_called_once_with(False)
    def test_hide_preserves_window_without_recovery(self):
        ui=self.make_ui()
        ui.hide()
        ui.root.withdraw.assert_not_called()
        ui.app.log.assert_called_once()
    def test_hide_stops_active_voice(self):
        ui=self.make_ui(ready=True)
        ui.voice_state="listening"
        ui.hide()
        ui.app.finish.assert_called_once_with("已停止。")
        ui.root.withdraw.assert_called_once()
    def test_native_tray_click_restore_message(self):
        # Unique class name avoids colliding with the running application.
        tray=tray_local.TrayIcon(tray_local.CLASS+"_test_"+str(os.getpid()))
        try:
            self.assertTrue(tray.ready.wait(5))
            if not tray.added:self.skipTest("Windows Explorer tray not available")
            self.assertTrue(tray_local.PostMessage(tray.hwnd,tray_local.WM_TRAY,1,tray_local.WM_LBUTTONUP))
            limit=time.monotonic()+3
            found=False
            while time.monotonic()<limit:
                try:
                    kind,val=tray.events.get(timeout=.2)
                    if kind=="reveal":found=True;break
                except queue.Empty:pass
            self.assertTrue(found)
        finally:tray.close()
        self.assertFalse(tray.added)
        self.assertIsNone(tray.hwnd)

if __name__=="__main__":unittest.main()
