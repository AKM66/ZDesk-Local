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
    def test_settings_dialog_apply_and_restart_restore(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            root=tk.Tk();root.withdraw()
            with patch.object(a,"config_path",return_value=path),patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"):
                try:
                    app=MagicMock()
                    overlay=ui.Overlay(app,root)
                    overlay.appearance_settings()
                    win=overlay.settings_window
                    def descendants(w):
                        for child in w.winfo_children():
                            yield child
                            yield from descendants(child)
                    controls=list(descendants(win))
                    spinners=[w for w in controls if isinstance(w,ttk.Spinbox)]
                    entries=[w for w in controls if isinstance(w,ttk.Entry) and not isinstance(w,ttk.Spinbox)]
                    self.assertEqual(len(spinners),2)
                    self.assertEqual(len(entries),2)
                    for widget,value in zip(spinners,("-200","999999")):
                        widget.delete(0,"end");widget.insert(0,value)
                    for widget,value in zip(entries,("#552244","#fa77be")):
                        widget.delete(0,"end");widget.insert(0,value)
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    root.update_idletasks()
                    self.assertIsNone(overlay.settings_window)
                    settings=a.load(path)
                    self.assertEqual((settings.x,settings.y),(0,root.winfo_screenheight()-overlay.height))
                    self.assertEqual(overlay.body.cget("bg"),"#552244")
                    self.assertEqual(root.winfo_x(),settings.x)
                    self.assertEqual(root.winfo_y(),settings.y)
                    overlay.set_mode("history");root.update_idletasks()
                    self.assertLessEqual(root.winfo_y()+root.winfo_height(),root.winfo_screenheight())
                    overlay.appearance_settings()
                    controls=list(descendants(overlay.settings_window))
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="恢复默认").invoke()
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    root.update_idletasks()
                    self.assertEqual(overlay.body.cget("bg"),a.DEFAULT_BG)
                    self.assertEqual(a.load(path).accent,a.DEFAULT_ACCENT)
                finally:root.destroy()
    def test_mouse_drag_does_not_move_or_save_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            root=tk.Tk();root.withdraw()
            with patch.object(a,"config_path",return_value=path),patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"):
                try:
                    overlay=ui.Overlay(MagicMock(),root)
                    root.deiconify();root.update_idletasks()
                    before=(root.winfo_x(),root.winfo_y())
                    # Both canvas and all header children must have no move binding.
                    for widget in (overlay.canvas,overlay.mark,overlay.mark.master,*[w for w in overlay.mark.master.winfo_children() if isinstance(w,tk.Label)]):
                        self.assertFalse(widget.bind("<B1-Motion>"))
                        widget.event_generate("<ButtonPress-1>",x=5,y=5)
                        widget.event_generate("<B1-Motion>",x=100,y=100)
                        widget.event_generate("<ButtonRelease-1>",x=100,y=100)
                    root.update_idletasks()
                    self.assertEqual((root.winfo_x(),root.winfo_y()),before)
                    self.assertFalse(path.exists())
                    # Explicit settings is still the supported position write path.
                    overlay.appearance_settings()
                    win=overlay.settings_window
                    def walk(w):
                        for child in w.winfo_children():
                            yield child
                            yield from walk(child)
                    controls=list(walk(win))
                    xs,ys=[w for w in controls if isinstance(w,ttk.Spinbox)]
                    xs.delete(0,"end");xs.insert(0,"123")
                    ys.delete(0,"end");ys.insert(0,"87")
                    next(w for w in controls if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    root.update_idletasks()
                    self.assertIsNone(overlay.settings_window, [w.cget("text") for w in controls if isinstance(w,tk.Label)] if overlay.settings_window else "")
                    self.assertEqual((root.winfo_x(),root.winfo_y()),(123,87),repr(a.load(path)))
                    self.assertEqual((a.load(path).x,a.load(path).y),(123,87))
                finally:root.destroy()
    def test_opacity_legacy_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            path.write_text(json.dumps({"x":30,"y":70,"background":"#19222f","accent":"#8ad5ff"}),encoding="utf-8")
            old=a.load(path)
            self.assertEqual((old.x,old.y,old.opacity),(30,70,96))
            for v in (20,65,100):
                new=a.Appearance(30,70,old.background,old.accent,v)
                a.save(new,path);self.assertEqual(a.load(path),new)
            for v in (0,19,101,True,65.5,"65"):
                with self.assertRaises(ValueError):a.Appearance(opacity=v).checked()
    def test_opacity_preview_cancel_apply_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            a.save(a.Appearance(30,70,opacity=80),path)
            root=tk.Tk();root.withdraw()
            with patch.object(a,"config_path",return_value=path),patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"):
                try:
                    overlay=ui.Overlay(MagicMock(),root)
                    self.assertAlmostEqual(float(root.attributes("-alpha")),0.8,delta=.01)
                    def controls(w):
                        for child in w.winfo_children():
                            yield child
                            yield from controls(child)
                    overlay.appearance_settings()
                    items=list(controls(overlay.settings_window))
                    next(w for w in items if isinstance(w,tk.Scale)).set(44)
                    root.update_idletasks()
                    self.assertAlmostEqual(float(root.attributes("-alpha")),0.44,delta=.01)
                    next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="取消").invoke()
                    self.assertEqual(a.load(path).opacity,80)
                    self.assertAlmostEqual(float(root.attributes("-alpha")),0.8,delta=.01)
                    overlay.appearance_settings();items=list(controls(overlay.settings_window))
                    next(w for w in items if isinstance(w,tk.Scale)).set(55)
                    next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    self.assertIsNone(overlay.settings_window)
                    self.assertEqual(a.load(path).opacity,55)
                    self.assertAlmostEqual(float(root.attributes("-alpha")),0.55,delta=.01)
                    overlay.appearance_settings();items=list(controls(overlay.settings_window))
                    next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="恢复默认").invoke()
                    next(w for w in items if isinstance(w,ttk.Button) and w.cget("text")=="应用").invoke()
                    self.assertEqual(a.load(path).opacity,96)
                    self.assertAlmostEqual(float(root.attributes("-alpha")),0.96,delta=.01)
                finally:root.destroy()
if __name__=="__main__":unittest.main()
