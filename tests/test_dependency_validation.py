"""Runtime observations for response-to-input dependency hypotheses."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import requests

from scripts.dependency_probe import main as dependency_probe_main
from examples.fastapi_demo.api import app
from src.sut.dependency_validation import (compare_binding_group, compare_dependency,
                                       probe_inferred_dependencies)
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import RequestCounter, execute_candidate
from src.representation.sequences import Dependency, infer_dependencies, response_reference
from tests.asgi_client import request_through_asgi
from src.evaluation.targets import branch_target


BASE_URL = "http://127.0.0.1:8000"


class DependencyValidationTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {
            (operation["method"], operation["path"]): operation
            for operation in operations
        }
        self.links = infer_dependencies(operations)

    def test_resource_link_changes_status_and_reaches_consumer_branch(self):
        link = self.links[("GET", "/resources/{resource_id}")][0]
        calls = []

        def send(**kwargs):
            calls.append((kwargs["method"], kwargs["url"]))
            return request_through_asgi(**kwargs)

        with patch("src.evaluation.execution.requests.request", side_effect=send):
            evidence = compare_dependency(
                link, self.by_source, BASE_URL,
                consumer_action={"method": "GET", "path": "/resources/{resource_id}",
                                 "params": {}, "path_params": {"resource_id": 45}},
                producer_action={"method": "POST", "path": "/resources",
                                 "params": {}, "json": {"value": 7}},
            )

        self.assertEqual(evidence.reset_path, "/__reset")
        self.assertEqual(evidence.bound_value, 1)
        self.assertEqual((evidence.standalone_status, evidence.linked_status), (404, 200))
        self.assertIn(branch_target("read_resource:in:1", True), evidence.gained_targets)
        self.assertTrue(evidence.observed_effect)
        self.assertEqual(sum(url.endswith("/__reset") for _, url in calls), 2)

    def test_catalog_link_gains_branch_even_with_same_http_status(self):
        link = self.links[("POST", "/orders")][0]
        standalone = {"method": "POST", "path": "/orders", "params": {},
                      "json": {"product_id": 0}}
        producer = {"method": "GET", "path": "/catalog", "params": {}}
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            evidence = compare_dependency(link, self.by_source, BASE_URL,
                                          standalone, producer)
            same_branch = compare_dependency(
                link, self.by_source, BASE_URL,
                {**standalone, "json": {"product_id": 7}}, producer,
            )

        self.assertEqual(evidence.reset_path, "/__reset")
        self.assertEqual(evidence.bound_value, 7)
        self.assertEqual((evidence.standalone_status, evidence.linked_status), (200, 200))
        self.assertIn(branch_target("create_order:eq:1", True), evidence.gained_targets)
        self.assertTrue(evidence.observed_effect)
        self.assertEqual(same_branch.gained_targets, frozenset())
        self.assertFalse(same_branch.observed_effect)

    def test_missing_response_field_is_inconclusive_instead_of_crashing(self):
        link = Dependency(
            producer=("GET", "/catalog"), response_path=("result", "missing"),
            consumer=("POST", "/orders"), input_location="json",
            input_path=("product_id",),
        )
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            evidence = compare_dependency(
                link, self.by_source, BASE_URL,
                consumer_action={"method": "POST", "path": "/orders", "params": {},
                                 "json": {"product_id": 0}},
                producer_action={"method": "GET", "path": "/catalog", "params": {}},
            )
        self.assertEqual(evidence.standalone_status, 200)
        self.assertIsNone(evidence.linked_status)
        self.assertIn("KeyError", evidence.error)
        self.assertFalse(evidence.observed_effect)

    def test_two_bindings_are_required_for_checkout_inner_true_branch(self):
        links = sorted(self.links[("POST", "/checkout")],
                       key=lambda link: link.input_path)
        prefix = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": response_reference(0, ("result", "product_id"))}},
        ]
        controls = [
            {"method": "POST", "path": "/checkout", "params": {},
             "json": {"order_id": value, "product_id": value}}
            for value in (0, 9)
        ]
        calls = []

        def send(**kwargs):
            calls.append((kwargs["method"], kwargs["url"]))
            return request_through_asgi(**kwargs)

        with patch("src.evaluation.execution.requests.request", side_effect=send):
            evidence = compare_binding_group(links, prefix, controls, BASE_URL,
                                             reset_path="/__reset")

        self.assertEqual(len(evidence.cases), 8)
        self.assertEqual(sum(url.endswith("/__reset") for _, url in calls), 8)
        self.assertEqual(len(calls), 32)
        self.assertEqual(evidence.http_requests, 32)
        self.assertTrue(all(case.http_requests == 4 for case in evidence.cases))
        self.assertTrue(all(case.status == 200 and case.error is None
                            for case in evidence.cases))
        for trial in (0, 1):
            cases = {case.bindings: case for case in evidence.cases
                     if case.trial == trial}
            self.assertFalse(cases[(False, False)].result["matched"])
            self.assertFalse(cases[(False, True)].result["matched"])
            self.assertFalse(cases[(True, False)].result["matched"])
            self.assertTrue(cases[(True, True)].result["matched"])
        self.assertIn(branch_target("checkout_order:eq:2", True),
                      evidence.exclusive_joint_targets)

    def test_controlled_group_requires_reset_and_matching_consumer(self):
        links = self.links[("POST", "/checkout")]
        prefix = [{"method": "GET", "path": "/catalog", "params": {}},
                  {"method": "POST", "path": "/orders", "params": {},
                   "json": {"product_id": 7}}]
        consumer = [{"method": "POST", "path": "/checkout", "params": {},
                     "json": {"product_id": 0, "order_id": 0}}]
        with self.assertRaisesRegex(ValueError, "reset path"):
            compare_binding_group(links, prefix, consumer, BASE_URL, None)
        with self.assertRaisesRegex(ValueError, "same consumer"):
            compare_binding_group(links + self.links[("POST", "/orders")],
                                  prefix, consumer, BASE_URL, "/__reset")

    def test_live_probe_entrypoint_reports_joint_target_through_asgi(self):
        output = io.StringIO()
        with (patch("src.sut.openapi_reader.requests.get",
                    side_effect=lambda url, timeout:
                    request_through_asgi("GET", url, timeout=timeout)),
              patch("src.evaluation.execution.requests.request",
                    side_effect=request_through_asgi),
              redirect_stdout(output)):
            dependency_probe_main()
        self.assertIn("checkout_order:eq:2", output.getvalue())
        self.assertIn("bindings=(True, True)", output.getvalue())
        self.assertIn("Total HTTP requests including OpenAPI: 93", output.getvalue())

    def test_every_inferred_group_is_probed_and_requests_are_counted(self):
        counter = RequestCounter()
        with patch("src.evaluation.execution.requests.request",
                   side_effect=request_through_asgi):
            reports = probe_inferred_dependencies(self.by_source, self.links,
                                                  BASE_URL, counter)
        self.assertEqual({report.consumer for report in reports}, set(self.links))
        self.assertTrue(all(report.reason is None for report in reports))
        self.assertEqual({report.consumer: report.http_requests for report in reports}, {
            ("GET", "/orders/{order_id}"): 16,
            ("GET", "/resources/{resource_id}"): 12,
            ("POST", "/checkout"): 32,
            ("POST", "/orders"): 12,
            ("POST", "/shipments"): 20,
        })
        self.assertEqual(counter.sent, 92)
        checkout = next(report for report in reports
                        if report.consumer == ("POST", "/checkout"))
        self.assertEqual(checkout.producer_sources,
                         (("GET", "/catalog"), ("POST", "/orders")))
        self.assertIn(branch_target("checkout_order:eq:2", True),
                      checkout.evidence.exclusive_joint_targets)

    def test_group_without_reset_is_skipped_without_requests(self):
        source = ("POST", "/submit")
        operations = {source: {**self.by_source[("POST", "/orders")],
                               "path": "/submit"},
                      ("GET", "/catalog"): self.by_source[("GET", "/catalog")]}
        link = Dependency(("GET", "/catalog"), ("result", "product_id"),
                          source, "json", ("product_id",))
        counter = RequestCounter()
        reports = probe_inferred_dependencies(operations, {source: [link]},
                                              BASE_URL, counter)
        self.assertEqual(reports[0].reason, "No configured reset path")
        self.assertEqual(counter.sent, 0)

    def test_request_counter_includes_failed_http_attempt(self):
        counter = RequestCounter()
        with patch("src.evaluation.execution.requests.request",
                   side_effect=[request_through_asgi("POST", BASE_URL + "/__reset"),
                                requests.ConnectionError("offline")]):
            with self.assertRaises(requests.ConnectionError):
                execute_candidate(
                    [{"method": "GET", "path": "/catalog", "params": {}}],
                    BASE_URL, reset_path="/__reset", request_counter=counter,
                )
        self.assertEqual(counter.sent, 2)


if __name__ == "__main__":
    unittest.main()
