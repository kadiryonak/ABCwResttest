"""Branch discovery and search across multiple REST operations."""

import random
import runpy
import unittest
from os import environ
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from examples.fastapi_demo.api import calculate_endpoint, transform_endpoint
from tests.asgi_client import request_through_asgi
from src.evaluation.targets import BRANCH, LINE, STATUS, branch_target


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

    @staticmethod
    def _run_main(**settings):
        random_state = random.getstate()
        try:
            with patch.dict(environ, settings):
                with patch("src.sut.openapi_reader.requests.get", side_effect=lambda url, timeout:
                           request_through_asgi("GET", url, timeout=timeout)):
                    with patch("src.evaluation.execution.requests.request",
                               side_effect=request_through_asgi):
                        with redirect_stdout(StringIO()):
                            return runpy.run_module("src.main", run_name="__main__")
        finally:
            random.setstate(random_state)

    def test_default_archive_search_covers_every_target(self):
        run = self._run_main()
        archive = run["archive"]
        self.assertEqual(len(archive.targets_of_kind(BRANCH)), 98)
        self.assertEqual(len(archive.targets_of_kind(LINE)), 89)
        self.assertEqual(len(archive.targets_of_kind(STATUS)), 19)
        # Negative testing also reaches every documented 422.
        self.assertEqual(archive.uncovered_targets, set())
        self.assertEqual(archive.server_errors, {})
        # Full coverage comes well before the budget; the rest explores.
        self.assertEqual(archive.trace[-1][1], 206)
        self.assertLess(archive.trace[-1][0], 3000)
        suite = archive.compact_suite()
        self.assertTrue(any(
            action["path"] == "/shipments" and action["json"]["weight"] == 42
            and action["json"]["receipt_id"] == {"$response": {
                "action": test.index(next(item for item in test
                                          if item["path"] == "/checkout")),
                "path": ["result", "receipt_id"]}}
            for test in suite for action in test
            if any(item["path"] == "/checkout" for item in test)
        ))
        # Stage 2: the minimized suite keeps every target when re-run and is
        # no larger than the greedy suite, in tests or in HTTP requests.
        minimized = run["suite"]
        self.assertTrue(minimized.verified)
        self.assertEqual(minimized.targets_after & minimized.targets_before,
                         minimized.targets_before)
        self.assertEqual(len(minimized.targets_before), 206)
        self.assertLessEqual(len(minimized.tests), len(suite))
        self.assertLessEqual(minimized.requests, minimized.selected_requests)
        self.assertLessEqual(minimized.requests, sum(map(len, suite)))
        self.assertGreater(minimized.http_requests, 0)

    def test_legacy_options_reproduce_target_ending_search(self):
        run = self._run_main(RESTTEST_SMART_SAMPLING="1", RESTTEST_NEGATIVE_RATE="0",
                             RESTTEST_FREE_STRUCTURE="0", RESTTEST_SEARCH="per_target")

        archive = run["archive"]
        self.assertEqual(len(run["dependency_reports"]), 5)
        self.assertTrue(all(item.evidence is not None
                            for item in run["dependency_reports"]))
        self.assertTrue(any(item.evidence.exclusive_joint_targets
                            for item in run["dependency_reports"]))
        self.assertGreater(run["http_counter"].sent,
                           run["archive"].evaluations)
        self.assertGreater(archive.evaluations, 0)
        self.assertEqual(len(archive.targets_of_kind(BRANCH)), 98)
        self.assertEqual(len(archive.targets_of_kind(LINE)), 89)
        self.assertEqual(len(archive.targets_of_kind(STATUS)), 19)
        self.assertEqual(archive.evaluations, 852)
        self.assertEqual(run["http_counter"].sent, 2079)
        # Every branch and line is covered. The documented 422 answers are not:
        # this sampler only produces schema-valid inputs (no negative testing).
        self.assertEqual(
            {str(target) for target in archive.uncovered_targets},
            {f"status:{operation}=4xx" for operation in (
                "GET /calculate", "GET /transform", "POST /checkout", "POST /orders",
                "POST /process/{item_id}", "POST /resources", "POST /shipments")},
        )
        self.assertEqual(archive.server_errors, {})
        self.assertEqual(
            {operation["path"] for operation in run["operations"]},
            {"/calculate", "/transform", "/process/{item_id}",
             "/resources", "/resources/{resource_id}", "/catalog", "/orders",
             "/orders/{order_id}", "/checkout", "/shipments"},
        )
        self.assertEqual(archive.branch_sources["transform:eq:2"], ("GET", "/transform"))
        self.assertIn(branch_target("transform:eq:2", True), archive.covered_targets)
        self.assertEqual(archive.branch_sources["process:eq:1"], ("POST", "/process/{item_id}"))
        self.assertIn(branch_target("process:eq:1", True), archive.covered_targets)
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
        # The four-call shipment chain also closes the checkout branches, so the
        # compact suite keeps it instead of a separate three-call checkout test.
        self.assertIn(branch_target("create_shipment:eq:2", True), archive.covered_targets)
        shipment_tests = [test for test in archive.compact_suite()
                          if [action["path"] for action in test] ==
                          ["/catalog", "/orders", "/checkout", "/shipments"]]
        self.assertTrue(any(
            test[2]["json"]["product_id"] == {"$response": {
                "action": 0, "path": ["result", "product_id"]}}
            and test[2]["json"]["order_id"] == {"$response": {
                "action": 1, "path": ["result", "order_id"]}}
            and test[3]["json"]["receipt_id"] == {"$response": {
                "action": 2, "path": ["result", "receipt_id"]}}
            and test[3]["json"]["weight"] == 42
            for test in shipment_tests
        ))

    def test_main_stops_at_configured_http_budget(self):
        random_state = random.getstate()
        try:
            with patch.dict(environ, {"RESTTEST_HTTP_BUDGET": "100",
                                     "RESTTEST_MAX_ACTIONS": "4"}):
                with patch("src.sut.openapi_reader.requests.get",
                           side_effect=lambda url, timeout:
                           request_through_asgi("GET", url, timeout=timeout)):
                    with patch("src.evaluation.execution.requests.request",
                               side_effect=request_through_asgi):
                        with redirect_stdout(StringIO()):
                            run = runpy.run_module("src.main", run_name="__main__")
        finally:
            random.setstate(random_state)
        self.assertLessEqual(run["http_counter"].sent, 100)
        self.assertEqual(run["http_counter"].limit, 100)
        self.assertTrue(run["abc"].budget_exhausted)
        self.assertEqual(run["MAX_ACTIONS"], 4)
        self.assertEqual(len(run["dependency_reports"]), 5)


if __name__ == "__main__":
    unittest.main()
