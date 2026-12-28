import unittest,tempfile
from pathlib import Path
from unittest.mock import patch,MagicMock
import app_actions as a
class ShowTests(unittest.TestCase):
    def test_basename_bounded(self):
        p=Path("E:/demo/report.docx")
        self.assertTrue(a._document_title_matches("report.docx - WPS Office",p))
        self.assertTrue(a._document_title_matches("report - WPS Office",p))
        self.assertFalse(a._document_title_matches("myreport.docx - WPS Office",p))
        self.assertFalse(a._document_title_matches("report.docx.old",p))
    def test_same_name_preexisting_not_confirmed_or_launched(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.docx";p.write_text("fixture")
            with patch("app_catalog.document_app",return_value=Path("E:/demo/wps.exe")),patch.object(a,"_editor_windows",return_value=[123]),patch.object(a.subprocess,"Popen") as launch:
                result=a.show_verified("wps",p)
                self.assertIs(result["verified"],False);launch.assert_not_called()
    def test_launch_exact_path_and_new_editor_after(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.docx";p.write_text("fixture")
            exe=Path("E:/demo/wps.exe")
            with patch("app_catalog.document_app",return_value=exe),patch.object(a,"_editor_windows",side_effect=[[],[123]]),patch.object(a.subprocess,"Popen") as launch,patch.object(a,"_pid",return_value=9):
                result=a.show_verified("wps",p)
                self.assertIs(result["verified"],True);self.assertEqual(result["hwnd"],123)
                self.assertEqual(launch.call_args.args[0],[str(exe),str(p)])
                self.assertFalse(launch.call_args.kwargs["shell"])
    def test_no_actual_window_not_verified(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.docx";p.write_text("fixture")
            exe=Path("E:/demo/wps.exe")
            with patch("app_catalog.document_app",return_value=exe),patch.object(a,"_editor_windows",return_value=[]),patch.object(a,"_wait_until",return_value=None),patch.object(a.subprocess,"Popen") as launch:
                result=a.show_verified("wps",p)
                self.assertIs(result["verified"],False);launch.assert_called_once()
    def test_explorer_recovers_exact_selection_once(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.docx";p.write_text("fixture")
            with patch.object(a.subprocess,"Popen") as launch,patch.object(a,"_wait_until",side_effect=[None,123,123]),patch.object(a,"_explorer_select_exact",return_value=True) as select,patch.object(a,"_pid",return_value=9):
                r=a.show_verified("explorer",p)
                self.assertIs(r["verified"],True);launch.assert_called_once();select.assert_called_once()
                self.assertEqual(select.call_args.args[:2],(123,p))
    def test_explorer_no_matching_folder_never_dispatches_selection(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"report.docx";p.write_text("fixture")
            with patch.object(a.subprocess,"Popen"),patch.object(a,"_wait_until",side_effect=[None,None]),patch.object(a,"_explorer_select_exact") as select:
                r=a.show_verified("explorer",p);self.assertIs(r["verified"],False);select.assert_not_called()
if __name__=="__main__":unittest.main()
