import socket
import unittest
from unittest import mock

import benchmark_acceptance_local as bench


class AcceptanceBoundaryTests(unittest.TestCase):
    def test_actual_entry_acceptance_default(self):
        result=bench.run_suite()
        self.assertTrue(result["all_passed"],result["results"])
        self.assertEqual((result["passed"],result["total"]),(5,5))
        self.assertTrue(all(x["local_model_socket_connections"]==0 for x in result["results"]))
        self.assertIn("removed",result["fixture_scope"])
        self.assertIn("simulated",result["gui"])
        cross=next(x for x in result["results"] if x["case"]=="cross_resume")
        self.assertEqual(cross["real"]["writer_calls"],1)
        self.assertEqual(cross["real"]["actual_source_read_calls"],1)
        self.assertTrue(cross["real"]["unchanged_file_id_size_mtime_hash_on_resume"])
        for name in ("permission_denied","cancel_before_save"):
            row=next(x for x in result["results"] if x["case"]==name)
            self.assertFalse(row["real"]["output_exists"]);self.assertEqual(row["real"]["writer_calls"],0)

    def test_variant_and_case_selection(self):
        result=bench.run_suite(["calculate","read_list"],variant=7)
        self.assertTrue(result["all_passed"],result["results"])
        self.assertEqual(result["total"],2)
        self.assertEqual(result["results"][0]["real"]["evaluator_value"],1815)
        with self.assertRaises(bench.AcceptanceError):bench.run_suite(["unknown"])

    def test_fixture_cleanup_on_error(self):
        saved=None
        with self.assertRaisesRegex(RuntimeError,"fixture failure"):
            with bench.fixture_root() as root:
                saved=root
                (root/"actual.txt").write_text("synthetic",encoding="utf-8")
                raise RuntimeError("fixture failure")
        self.assertIsNotNone(saved);self.assertFalse(saved.exists())

    def test_facts_reject_swapped_missing_or_conflicting(self):
        bench.assert_facts("温度传感器共有17个；继电器29个。",("17","29"))
        bench.assert_facts("17个温度传感器，29个继电器",("17","29"))
        for bogus in (
            "温度传感器29个；继电器17个。",
            "温度传感器29继电器17",
            "温度传感器117个；继电器29个。",
            "正确的数字是17和29，但不是设备数量。",
            "温度传感器17个；继电器29个；温度传感器55个。",
        ):
            with self.subTest(bogus=bogus),self.assertRaises(bench.AcceptanceError):
                bench.assert_facts(bogus,("17","29"))

    def test_default_network_fence_blocks_before_dns_or_connect(self):
        with bench.network_fence(False) as calls:
            for host in ("example.com","127.0.0.1"):
                with self.assertRaises(bench.AcceptanceError):
                    socket.getaddrinfo(host,11435)
            self.assertEqual(calls,[])
        # Live-model mode is opt-in but still denies all other destinations.
        with bench.network_fence(True) as calls:
            with self.assertRaises(bench.AcceptanceError):
                socket.getaddrinfo("example.com",443)
            with self.assertRaises(bench.AcceptanceError):
                socket.getaddrinfo("127.0.0.1",80)
            self.assertEqual(calls,[])

    def test_fabricated_model_content_not_counted_as_acceptance(self):
        # A false "verified" UI outcome must not become benchmark success when
        # real independent output readback disagrees with source facts.
        with mock.patch.object(bench.Harness,"generate",return_value='{"text":"温度传感器99个；继电器88个。","sources":["s1"]}'):
            result=bench.run_suite(["cross_resume"])
        self.assertFalse(result["all_passed"])
        self.assertEqual(result["passed"],0)
        self.assertIn("fact",result["results"][0]["error"])


if __name__=="__main__":
    unittest.main()
