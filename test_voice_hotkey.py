import unittest,queue
from unittest.mock import MagicMock,patch
import zdesk_ui as ui

class VoiceHotkeyTests(unittest.TestCase):
    def test_two_chords_dispatch_only_registered_ids_and_release(self):
        h=ui.GlobalHotkey.__new__(ui.GlobalHotkey);h.events=queue.SimpleQueue();h.closed=False
        messages=iter([ui.GlobalHotkey.OVERLAY_ID,ui.GlobalHotkey.VOICE_ID,0x7777])
        def message(ptr,*unused):
            try:i=next(messages)
            except StopIteration:return 0
            ptr._obj.message=0x0312;ptr._obj.wParam=i
            return 1
        with patch.object(ui.KERNEL,"GetCurrentThreadId",return_value=7),patch.object(ui.USER,"PeekMessageW"),patch.object(ui.USER,"RegisterHotKey",return_value=True) as register,patch.object(ui.USER,"GetMessageW",side_effect=message),patch.object(ui.USER,"UnregisterHotKey") as unregister:
            h.run()
        self.assertEqual([x.args for x in register.call_args_list],[(None,0x5A44,0x4006,0x20),(None,0x5A45,0x4003,0x20)])
        self.assertEqual([h.events.get_nowait() for _ in range(4)],[("registered",True),("voice_registered",True),("toggle",True),("voice_toggle",True)])
        self.assertTrue(h.events.empty())
        self.assertEqual([x.args for x in unregister.call_args_list],[(None,0x5A44),(None,0x5A45)])
    def test_voice_binds_even_if_overlay_chord_unavailable(self):
        h=ui.GlobalHotkey.__new__(ui.GlobalHotkey);h.events=queue.SimpleQueue();h.closed=False
        with patch.object(ui.KERNEL,"GetCurrentThreadId",return_value=7),patch.object(ui.USER,"PeekMessageW"),patch.object(ui.USER,"RegisterHotKey",side_effect=[False,True]),patch.object(ui.USER,"GetMessageW",return_value=0),patch.object(ui.USER,"UnregisterHotKey") as unregister:
            h.run()
        self.assertEqual(h.events.get_nowait(),("registered",False))
        self.assertEqual(h.events.get_nowait(),("voice_registered",True))
        unregister.assert_called_once_with(None,0x5A45)
    def fixture(self):
        o=ui.Overlay.__new__(ui.Overlay);o.root=MagicMock();o.app=MagicMock()
        o.voice_state="off";o.app.voice_enabled=False;o.busy=False;o.task_snapshot=None
        o.settings_window=None;o.reveal=MagicMock()
        return o
    def test_hidden_start_is_user_initiated(self):
        o=self.fixture()
        with patch.object(ui.USER,"GetForegroundWindow",return_value=0):
            o.voice_hotkey()
        o.reveal.assert_called_once();o.app.toggle_voice.assert_called_once()
    def test_busy_or_settings_not_interrupted(self):
        o=self.fixture();o.busy=True
        o.voice_hotkey();o.app.toggle_voice.assert_not_called();o.reveal.assert_not_called()
        o.busy=False;o.settings_window=MagicMock()
        o.voice_hotkey();o.settings_window.lift.assert_called_once();o.app.toggle_voice.assert_not_called()
    def test_active_voice_chord_calls_existing_interrupt_or_stop(self):
        for state in ("listening","speaking","thinking"):
            o=self.fixture();o.voice_state=state;o.app.voice_enabled=True
            o.voice_hotkey()
            o.app.toggle_voice.assert_called_once();o.reveal.assert_not_called()
if __name__=="__main__":unittest.main()
