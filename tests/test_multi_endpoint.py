"""Branch discovery and search across multiple REST operations."""

import random
import runpy
import unittest
from os import environ
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from src.sut.api import calculate_endpoint, transform_endpoint
from tests.asgi_client import request_through_asgi


class MultiEndpointTests(unittest.TestCase):
    def test_each_endpoint_returns_only_its_own_catalog(self):
        calculate_response = calculate_endpoint(17)
        transform_response = transform_endpoint(17)

        self.assertTrue(all(
            branch_id.startswith(("calculate:", "calculate_bonus:"))
            for branch_id in calculate_response["branch_catalog"]
        ))
        self.assertEqual(transform_response["result"], 170)
        self.assertEqual(transform_response["branch_catalog"], (
            "transform:lt:1", "transform:eq:2", "transform:ge:3",
        ))
        self.assertEqual(transform_response["branch_distances"]["transform:eq:2"]["true"], 0)
        self.assertNotIn("calculate:eq:1", transform_response["branch_distances"])

    def test_main_discovers_and_covers_all_operations(self):
        random_state = random.getstate()
        try:
            with patch("src.openapi_reader.requests.get", side_effect=lambda url, timeout:
                       request_through_asgi("GET", url, timeout=timeout)):
                with patch("src.sampler.requests.request", side_effect=request_through_asgi):
                    with redirect_stdout(StringIO()):
                        run = runpy.run_module("src.main", run_name="__main__")
        finally:
            random.setstate(random_state)

        archive = run["archive"]
        self.assertEqual(len(run["dependency_reports"]), 4)
        self.assertTrue(all(item.evidence is not None
                            for item in run["dependency_reports"]))
        self.assertTrue(any(item.evidence.exclusive_joint_targets
                            for item in run["dependency_reports"]))
        self.assertGreater(run["http_counter"].sent,
                           run["archive"].evaluations)
        self.assertGreater(archive.evaluations, 0)
        self.assertEqual(len(archive.targets), 94)
        self.assertEqual(archive.uncovered_targets, set())
        self.assertEqual(
            {operation["path"] for operation in run["operations"]},
            {"/calculate", "/transform", "/process/{item_id}",
             "/resources", "/resources/{resource_id}", "/catalog", "/orders",
             "/orders/{order_id}", "/checkout"},
        )
        self.assertEqual(archive.branch_sources["transform:eq:2"], ("GET", "/transform"))
        self.assertIn(("transform:eq:2", True), archive.covered_targets)
        self.assertEqual(archive.branch_sources["process:eq:1"], ("POST", "/process/{item_id}"))
        self.assertIn(("process:eq:1", True), archive.covered_targets)
        self.assertIn(
            ("/transform", 17),
            {(test[0]["path"], test[0]["params"]["x"]) for test in archive.compact_suite()
             if "x" in test[0]["params"]},
        )
        self.assertIn(
            7,
            {test[0]["path_params"]["item_id"] for test in archive.compact_suite()
             if test[0]["path"] == "/process/{item_id}"},
        )
        self.assertEqual(
            archive.branch_sources["read_resource:in:1"],
            ("GET", "/resources/{resource_id}"),
        )
        self.assertTrue(any(
            len(test) == 2 and test[0]["path"] == "/resources"
            and test[1]["path"] == "/resources/{resource_id}"
            for test in archive.compact_suite()
        ))
        self.assertTrue(any(
            len(test) == 3 and [action["path"] for action in test] ==
            ["/catalog", "/orders", "/orders/{order_id}"]
            for test in archive.compact_suite()
        ))
        self.assertTrue(any(
            len(test) == 3 and test[-1]["path"] == "/checkout"
            and test[-1]["json"]["product_id"]["$response"]["action"] == 0
            and test[-1]["json"]["order_id"]["$response"]["action"] == 1
            for test in archive.compact_suite()
        ))

    def test_main_stops_at_configured_http_budget(self):
        random_state = random.getstate()
        try:
            with patch.dict(environ, {"RESTTEST_HTTP_BUDGET": "100",
                                     "RESTTEST_MAX_ACTIONS": "4"}):
                with patch("src.openapi_reader.requests.get",
                           side_effect=lambda url, timeout:
                           request_through_asgi("GET", url, timeout=timeout)):
                    with patch("src.sampler.requests.request",
                               side_effect=request_through_asgi):
                        with redirect_stdout(StringIO()):
                            run = runpy.run_module("src.main", run_name="__main__")
        finally:
            random.setstate(random_state)
        self.assertLessEqual(run["http_counter"].sent, 100)
        self.assertEqual(run["http_counter"].limit, 100)
        self.assertTrue(run["abc"].budget_exhausted)
        self.assertEqual(run["MAX_ACTIONS"], 4)
        self.assertEqual(len(run["dependency_reports"]), 4)


if __name__ == "__main__":
    unittest.main()
