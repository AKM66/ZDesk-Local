import json,queue,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import tkinter as tk
from tkinter import ttk
import appearance_local as a
import zdesk_ui as ui
import tray_local

class AppearanceTests(unittest.TestCase):
    def test_clamp_both_axes_and_resize(self):
        self.assertEqual(a.clamp_position(-50,5000,510,185,2560,1440),(0,1255))
        self.assertEqual(a.clamp_position(4000,4000,510,735,1920,1080),(1410,345))
        self.assertEqual(a.clamp_position(5,8,1000,1000,800,600),(0,0))
    def test_config_roundtrip_and_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            v=a.Appearance(50,77,"#773344","#aa0099")
            a.save(v,path)
            self.assertEqual(a.load(path),v)
            self.assertEqual(list(Path(tmp).iterdir()),[path])
            path.write_text("invalid",encoding="utf-8")
            self.assertEqual(a.load(path),a.Appearance())
            for bad in ("#010203","bad","#abc"):
                with self.assertRaises(ValueError):a.save(a.Appearance(0,0,bad,"#aa0099"),path)
            self.assertEqual(path.read_text(encoding="utf-8"),"invalid")
    def test_palette_dark_light_and_default(self):
        normal=a.Palette();self.assertEqual(normal.color(ui.BG),ui.BG)
        for background,accent in (("#ffffff","#ffff00"),("#111111","#000000"),("#6c657a","#ad0abe")):
            palette=a.Palette(a.Appearance(1,2,background,accent))
            self.assertEqual(palette.color(ui.BG),background)
            for text in (ui.TEXT,ui.ACCENT,ui.MUTED):
                fg=palette.color(text);l1,l2=a.luminance(fg),a.luminance(background)
                self.assertGreaterEqual((max(l1,l2)+.05)/(min(l1,l2)+.05),4.45)
            image=ui.composer_image(480,49,False,1,palette.color)
            self.assertEqual(image.getpixel((240,24)),a.rgb(palette.color(ui.FIELD)))
    def test_native_menu_settings_event(self):
        tray=tray_local.TrayIcon.__new__(tray_local.TrayIcon);tray.events=queue.SimpleQueue()
        with patch.object(tray_local,"CreatePopupMenu",return_value=1),patch.object(tray_local,"AppendMenu") as append,patch.object(tray_local,"GetCursorPos",return_value=True),patch.object(tray_local,"SetForegroundWindow"),patch.object(tray_local,"TrackPopupMenu",return_value=3),patch.object(tray_local,"PostMessage"),patch.object(tray_local,"DestroyMenu"):
            tray._menu(100)
        self.assertIn((1,0,3,"设置…"),[x.args for x in append.call_args_list])
        self.assertEqual(tray.events.get_nowait(),("settings",True))
    def test_inline_settings_apply_and_restart_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            root=tk.Tk();root.withdraw()
            with patch.object(a,"config_path",return_value=path),patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"):
                try:
                    app=MagicMock()
                    overlay=ui.Overlay(app,root)
                    overlay.appearance_settings()
                    win=overlay.settings_panel
                    self.assertIs(win.winfo_toplevel(),root)
                    self.assertEqual(overlay.mode,'settings')
                    self.assertFalse(any(isinstance(w,tk.Toplevel) for w in root.winfo_children()))
                    self.assertFalse(overlay.composer_field.winfo_manager())
                    def descendants(w):
                        for child in w.winfo_children():
                            yield child
                            yield from descendants(child)
                    controls=list(descendants(win))
                    spinners=[w for w in controls if isinstance(w,ttk.Spinbox)]
                    entries=[w for w in controls if isinstance(w,ttk.Entry) and not isinstance(w,ttk.Spinbox)]
                    self.assertEqual(len(spinners),2)
                    self.assertEqual(len(entries),2)
                    apply_button=next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用")
                    self.assertTrue(apply_button.winfo_ismapped())
                    self.assertLessEqual(apply_button.winfo_rooty()+apply_button.winfo_height(),root.winfo_rooty()+root.winfo_height())
                    color_button=next(w for w in controls if isinstance(w,tk.Button) and w.cget("bg")=="#142b23")
                    color_button.invoke();self.assertEqual(entries[0].get(),"#142b23")
                    self.assertFalse(any(isinstance(w,tk.Toplevel) for w in root.winfo_children()))
                    for widget,value in zip(spinners,("-200","999999")):
                        widget.delete(0,"end");widget.insert(0,value)
                    for widget,value in zip(entries,("#552244","#fa77be")):
                        widget.delete(0,"end");widget.insert(0,value)
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    root.update_idletasks()
                    self.assertIsNone(overlay.settings_panel)
                    self.assertEqual(overlay.mode,"compact")
                    self.assertTrue(overlay.composer_field.winfo_manager())
                    settings=a.load(path)
                    self.assertEqual((settings.x,settings.y),(0,root.winfo_screenheight()-overlay.height))
                    self.assertEqual(overlay.body.cget("bg"),"#552244")
                    self.assertEqual(root.winfo_x(),settings.x)
                    self.assertEqual(root.winfo_y(),settings.y)
                    overlay.set_mode("history");root.update_idletasks()
                    self.assertLessEqual(root.winfo_y()+root.winfo_height(),root.winfo_screenheight())
                    overlay.appearance_settings()
                    controls=list(descendants(overlay.settings_panel))
                    self.assertIs(overlay.settings_panel.winfo_toplevel(),root)
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="恢复默认").invoke()
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    root.update_idletasks()
                    self.assertEqual(overlay.body.cget("bg"),a.DEFAULT_BG)
                    self.assertEqual(a.load(path).accent,a.DEFAULT_ACCENT)
                    old=(root.winfo_x(),root.winfo_y(),overlay.mode)
                    overlay.appearance_settings();overlay.escape();root.update_idletasks()
                    self.assertEqual((root.winfo_x(),root.winfo_y(),overlay.mode),old)
                    self.assertIsNone(overlay.settings_panel)
                finally:root.destroy()
if __name__=="__main__":unittest.main()
