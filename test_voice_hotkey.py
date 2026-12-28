import queue
import tkinter as tk
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import zdesk_ui as ui


class VoiceHotkeyTests(unittest.TestCase):
    def test_windows_registers_only_existing_overlay_chord(self):
        h=ui.GlobalHotkey.__new__(ui.GlobalHotkey)
        h.events=queue.SimpleQueue();h.closed=False
        with patch.object(ui.KERNEL,"GetCurrentThreadId",return_value=7),patch.object(ui.USER,"PeekMessageW"),patch.object(ui.USER,"RegisterHotKey",return_value=True) as register,patch.object(ui.USER,"GetMessageW",return_value=0),patch.object(ui.USER,"UnregisterHotKey") as unregister:
            h.run()
        register.assert_called_once_with(None,0x5A44,0x4006,0x20)
        unregister.assert_called_once_with(None,0x5A44)

    def fixture(self):
        o=ui.Overlay.__new__(ui.Overlay);o.root=MagicMock();o.app=MagicMock()
        o.root.state.return_value="normal";o.user_hidden=False;o.settings_window=None
        o.voice_state="off";o.app.voice_enabled=False;o.busy=False;o.task_snapshot=None
        o._voice_hotkey_down=False
        widget=MagicMock();widget.winfo_toplevel.return_value=o.root
        return o,SimpleNamespace(widget=widget,state=0)

    def press(self,o,event,foreground=101):
        with patch.object(ui.USER,"GetForegroundWindow",return_value=foreground),patch.object(ui.USER,"GetAncestor",return_value=101):
            return o.voice_hotkey(event)

    def test_visible_inactive_or_hidden_window_does_not_activate(self):
        o,e=self.fixture()
        self.assertIsNone(self.press(o,e,foreground=102))
        o.user_hidden=True
        self.assertIsNone(self.press(o,e))
        o.user_hidden=False;o.root.state.return_value="withdrawn"
        self.assertIsNone(self.press(o,e))
        o.app.begin_push_to_talk.assert_not_called()

    def test_active_window_slows_repeat_and_preserves_input(self):
        o,e=self.fixture()
        self.assertEqual(self.press(o,e),"break")
        self.assertEqual(self.press(o,e),"break")
        o.app.begin_push_to_talk.assert_called_once()
        with patch.object(o,"voice_window_active",return_value=True):o.release_voice_hotkey()
        o.app.end_push_to_talk.assert_called_once()
        self.assertEqual(self.press(o,e),"break")
        self.assertEqual(o.app.begin_push_to_talk.call_count,2)
        o.app.goal.delete.assert_not_called()

    def test_settings_other_toplevel_do_not_start(self):
        o,e=self.fixture();o.settings_window=MagicMock()
        self.assertIsNone(self.press(o,e))
        o.settings_window=None;e.widget.winfo_toplevel.return_value=MagicMock()
        self.assertIsNone(self.press(o,e))
        o.app.begin_push_to_talk.assert_not_called()

    def test_release_focus_loss_cancels_instead_of_submitting(self):
        o,e=self.fixture();self.press(o,e)
        with patch.object(o,"voice_window_active",return_value=False):o.release_voice_hotkey()
        o.app.cancel_push_to_talk.assert_called_once()
        o.app.end_push_to_talk.assert_not_called()

    def test_ctrl_alt_or_shift_alt_does_not_start(self):
        o,e=self.fixture()
        for state in (4,1):
            e.state=state;self.assertIsNone(self.press(o,e))
        o.app.begin_push_to_talk.assert_not_called()

    def test_real_tk_binding_precedes_text_class_without_global_registration(self):
        try:root=tk.Tk()
        except tk.TclError:self.skipTest("Tk unavailable")
        try:
            root.withdraw()
            frame=tk.Frame(root);field=tk.Text(frame);field.pack();frame.pack()
            o=ui.Overlay.__new__(ui.Overlay);o.root=root
            o.voice_hotkey=MagicMock(return_value="break")
            o.release_voice_hotkey=MagicMock()
            with patch.object(ui.USER,"RegisterHotKey") as register:
                o.bind_voice_shortcut()
            register.assert_not_called()
            self.assertEqual(field.bindtags()[0],"ZDeskVoiceShortcut")
            self.assertTrue(root.bind_class("ZDeskVoiceShortcut","<Alt-KeyPress-space>"))
            popup=tk.Toplevel(root);other=tk.Text(popup)
            self.assertNotIn("ZDeskVoiceShortcut",other.bindtags())
        finally:root.destroy()


if __name__=="__main__":unittest.main()
