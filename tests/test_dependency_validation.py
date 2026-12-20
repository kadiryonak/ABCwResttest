"""Runtime observations for response-to-input dependency hypotheses."""

import unittest
from unittest.mock import patch

from src.api import app
from src.dependency_validation import compare_dependency
from src.openapi_reader import parse_operations
from src.sequences import Dependency, infer_dependencies
from tests.asgi_client import request_through_asgi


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

        with patch("src.sampler.requests.request", side_effect=send):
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
        self.assertIn(("read_resource:in:1", True), evidence.gained_targets)
        self.assertTrue(evidence.observed_effect)
        self.assertEqual(sum(url.endswith("/__reset") for _, url in calls), 2)

    def test_catalog_link_gains_branch_even_with_same_http_status(self):
        link = self.links[("POST", "/orders")][0]
        standalone = {"method": "POST", "path": "/orders", "params": {},
                      "json": {"product_id": 0}}
        producer = {"method": "GET", "path": "/catalog", "params": {}}
        with patch("src.sampler.requests.request", side_effect=request_through_asgi):
            evidence = compare_dependency(link, self.by_source, BASE_URL,
                                          standalone, producer)
            same_branch = compare_dependency(
                link, self.by_source, BASE_URL,
                {**standalone, "json": {"product_id": 7}}, producer,
            )

        self.assertEqual(evidence.reset_path, "/__reset")
        self.assertEqual(evidence.bound_value, 7)
        self.assertEqual((evidence.standalone_status, evidence.linked_status), (200, 200))
        self.assertIn(("create_order:eq:1", True), evidence.gained_targets)
        self.assertTrue(evidence.observed_effect)
        self.assertEqual(same_branch.gained_targets, frozenset())
        self.assertFalse(same_branch.observed_effect)

    def test_missing_response_field_is_inconclusive_instead_of_crashing(self):
        link = Dependency(
            producer=("GET", "/catalog"), response_path=("result", "missing"),
            consumer=("POST", "/orders"), input_location="json",
            input_path=("product_id",),
        )
        with patch("src.sampler.requests.request", side_effect=request_through_asgi):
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


if __name__ == "__main__":
    unittest.main()
