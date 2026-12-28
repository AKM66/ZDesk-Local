import json,queue,tempfile,unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
import tkinter as tk
from tkinter import ttk
import appearance_local as a
import zdesk_ui as ui
import tray_local
from tray_popup import menu_position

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
    def test_native_right_click_dispatches_single_menu_event(self):
        tray=tray_local.TrayIcon.__new__(tray_local.TrayIcon);tray.events=queue.SimpleQueue()
        def cursor(pos):
            pos._obj.x=1700;pos._obj.y=1045;return True
        with patch.object(tray_local,"GetCursorPos",side_effect=cursor),patch.object(tray_local,"SetForegroundWindow"),patch.object(tray_local,"TrackPopupMenu") as native:
            tray._menu(100)
            native.assert_not_called()
        self.assertEqual(tray.events.get_nowait(),("menu",(1700,1045)))
        self.assertTrue(tray.events.empty())
        self.assertEqual(menu_position(1920,1080,330,410,1920,1080),(1590,664))
        self.assertEqual(menu_position(0,0,330,410,1920,1080),(0,10))
    def test_tray_menu_apply_while_main_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"appearance.json"
            root=tk.Tk();root.withdraw()
            with patch.object(a,"config_path",return_value=path),patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"):
                try:
                    app=MagicMock()
                    overlay=ui.Overlay(app,root)
                    root.withdraw();root.update_idletasks()
                    overlay.show_tray_menu((root.winfo_screenwidth()-20,root.winfo_screenheight()-20))
                    popup=overlay.tray_popup;win=popup.win
                    self.assertEqual(root.state(),"withdrawn")
                    self.assertTrue(win.winfo_ismapped())
                    self.assertTrue(win.overrideredirect())
                    self.assertEqual(sum(isinstance(w,tk.Toplevel) for w in root.winfo_children()),1)
                    self.assertEqual(overlay.mode,"compact")
                    self.assertLessEqual(win.winfo_x()+win.winfo_width(),root.winfo_screenwidth())
                    self.assertLessEqual(win.winfo_y()+win.winfo_height(),root.winfo_screenheight())
                    def descendants(w):
                        for child in w.winfo_children():
                            yield child
                            yield from descendants(child)
                    controls=list(descendants(win))
                    preset=next(w for w in controls if isinstance(w,tk.Button) and w.cget("bg")=="#142b23")
                    preset.invoke();self.assertEqual(popup.bg.get(),"#142b23")
                    self.assertEqual(sum(isinstance(w,tk.Toplevel) for w in root.winfo_children()),1)
                    popup.x.set("-200");popup.y.set("999999")
                    popup.bg.set("#552244");popup.accent.set("#fa77be")
                    popup.apply_button.invoke();root.update_idletasks()
                    self.assertIsNone(overlay.tray_popup, popup.message.cget('text') if overlay.tray_popup else '')
                    self.assertEqual(root.state(),"withdrawn")
                    settings=a.load(path)
                    self.assertEqual((settings.x,settings.y),(0,root.winfo_screenheight()-overlay.height))
                    self.assertEqual(overlay.body.cget("bg"),"#552244")
                    overlay.reveal();root.update_idletasks()
                    self.assertEqual(root.winfo_x(),settings.x)
                    self.assertEqual(root.winfo_y(),settings.y)
                    overlay.set_mode("history");root.update_idletasks()
                    self.assertLessEqual(root.winfo_y()+root.winfo_height(),root.winfo_screenheight())
                    origin=(root.winfo_x(),root.winfo_y(),overlay.mode)
                    overlay.show_tray_menu((100,100))
                    popup=overlay.tray_popup;popup.reset_button.invoke()
                    popup.close()
                    self.assertEqual(a.load(path),settings)
                    self.assertEqual((root.winfo_x(),root.winfo_y(),overlay.mode),origin)
                    overlay.show_tray_menu((100,100));popup=overlay.tray_popup
                    popup.reset_button.invoke();popup.apply_button.invoke();root.update_idletasks()
                    self.assertEqual(overlay.body.cget("bg"),a.DEFAULT_BG)
                    self.assertEqual(a.load(path).accent,a.DEFAULT_ACCENT)
                    self.assertEqual(overlay.mode,"history")
                    overlay.show_tray_menu((100,100))
                    overlay.show_tray_menu((100,100))
                    self.assertIsNone(overlay.tray_popup)
                finally:root.destroy()
    def test_menu_locked_during_active_task(self):
        root=tk.Tk();root.withdraw()
        with patch.object(ui,"GlobalHotkey"),patch.object(ui,"TrayIcon"),patch.object(a,"load",return_value=a.Appearance()),patch.object(a,"save") as save:
            try:
                overlay=ui.Overlay(MagicMock(),root)
                overlay.busy=True
                overlay.show_tray_menu((100,100))
                popup=overlay.tray_popup
                self.assertEqual(str(popup.apply_button.cget("state")),"disabled")
                popup.apply()
                save.assert_not_called()
                popup.close()
            finally:root.destroy()
if __name__=="__main__":unittest.main()
