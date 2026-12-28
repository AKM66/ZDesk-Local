import unittest,tempfile,json
from pathlib import Path
from unittest.mock import patch
import file_permissions as perm,diagnostics_local as diag,task_progress

class DiagnosticsTests(unittest.TestCase):
    def test_internal_metadata_only_and_recreate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);file=root/".zdesk-state"/"logs"/"events.jsonl"
            with patch.object(perm,"INSTALL",root),perm.strict_tests():
                tracker=task_progress.Tracker()
                rec=diag.Recorder(file)
                rec.record(tracker.begin(1,label="secret name and C:/secret-file.txt"))
                rec.record(tracker.advance(1,"executing","more private text",1,2))
                rows=[json.loads(x) for x in file.read_text().splitlines()]
                self.assertEqual(len(rows),2);self.assertNotIn("secret",file.read_text())
                self.assertEqual(rows[-1]["step"],1)
                file.unlink()
                rec.record(tracker.finish(1,"verified","private result"))
                self.assertTrue(file.is_file());self.assertNotIn("private",file.read_text())
    def test_blocked_external_path_not_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);file=root/"outside"/"log.jsonl"
            with patch.object(perm,"INSTALL",root/"install"),perm.strict_tests():
                diag.Recorder(file).record(task_progress.Tracker().begin(1))
            self.assertFalse(file.exists())
