import unittest
from types import SimpleNamespace
import tkinter as tk
from zdesk_ui import Overlay, composer_image, FIELD, FIELD_FOCUS, FIELD_FOCUS_RIM

def noop(*args):pass

class ComposerFocusTest(unittest.TestCase):
    def test_shell_focus_highlight_same_size(self):
        a=composer_image(480,49,False);b=composer_image(480,49,True)
        self.assertEqual(a.size,b.size)
        self.assertEqual(a.getpixel((240,24)),tuple(bytes.fromhex(FIELD[1:])))
        self.assertEqual(b.getpixel((240,24)),tuple(bytes.fromhex(FIELD_FOCUS[1:])))
        self.assertEqual(b.getpixel((240,1)),tuple(bytes.fromhex(FIELD_FOCUS_RIM[1:])))
    def test_native_tk_focus_feedback_and_placeholder(self):
        root=tk.Tk();root.withdraw()
        try:
            o=Overlay.__new__(Overlay);o.root=root;o.scale=1;o.body=tk.Frame(root);o.body.pack(fill="both",expand=True)
            o.app=SimpleNamespace(enter_chat=noop,start_chat=noop,toggle_voice=noop,finish=noop)
            o.width=510;o.make_composer();o.make_status();root.update_idletasks()
            self.assertTrue(o.placeholder.place_info())
            self.assertIn("FocusIn",str(o.app.goal.bind()))
            self.assertIn("FocusOut",str(o.app.goal.bind()))
            # Fire the same transitions as native focus events; no requirement
            # to steal foreground from another application during unit tests.
            o.set_composer_focus(True)
            self.assertEqual(o.app.goal.cget("bg"),FIELD_FOCUS)
            self.assertFalse(o.placeholder.place_info())
            self.assertEqual(o.hint.cget("text"),"输入中 · Enter ↵")
            self.assertGreaterEqual(int(o.app.goal.cget("insertwidth")),2)
            o.app.goal.insert("1.0","你好");o.sync_placeholder()
            self.assertFalse(o.placeholder.place_info())
            o.set_composer_focus(False)
            self.assertEqual(o.app.goal.cget("bg"),FIELD)
            self.assertFalse(o.placeholder.place_info())
            self.assertEqual(o.app.goal.get("1.0","end-1c"),"你好")
            o.app.goal.delete("1.0","end");o.sync_placeholder()
            self.assertTrue(o.placeholder.place_info())
            o.set_composer_focus(True);o.sync_placeholder()
            self.assertFalse(o.placeholder.place_info())
        finally:root.destroy()
