"""Real FastAPI routing for two-request resource sequences."""

import random
import unittest
from unittest.mock import patch

from examples.fastapi_demo.api import app
from src.evaluation.archive import TestArchive
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.representation.sequences import Dependency, infer_dependencies, mutate_sequence, response_reference, sample_sequence, validate_sequence
from tests.asgi_client import request_through_asgi


BASE_URL = "http://127.0.0.1:8000"


class StatefulTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {
            (operation["method"], operation["path"]): operation
            for operation in operations
        }

    def test_post_get_reference_and_merged_feedback(self):
        candidate = [
            {"method": "POST", "path": "/resources", "params": {},
             "json": {"value": 7}},
            {"method": "GET", "path": "/resources/{resource_id}", "params": {},
             "path_params": {"resource_id": response_reference(0, ("result", "id"))}},
        ]
        archive = TestArchive()
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            response, payload = execute_candidate(
                candidate, BASE_URL, archive, reset_path="/__reset"
            )
            missing, missing_payload = execute_candidate(
                [{"method": "GET", "path": "/resources/{resource_id}",
                  "params": {}, "path_params": {"resource_id": 1}}],
                BASE_URL, archive, reset_path="/__reset",
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(payload["action_results"]), 2)
        self.assertEqual(payload["action_results"][0]["result"]["id"], 1)
        self.assertEqual(payload["result"], {"found": True, "value": 7, "special": True})
        self.assertEqual(payload["branch_distances"]["read_resource:in:1"]["true"], 0)
        self.assertEqual(payload["branch_distances"]["read_resource:eq:2"]["true"], 0)
        self.assertEqual(archive.branch_sources["read_resource:eq:2"],
                         ("GET", "/resources/{resource_id}"))
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing_payload["branch_distances"]["read_resource:in:1"]["false"], 0)
        self.assertEqual(archive.evaluations, 2)

    def test_sampling_and_mutation_change_sequence_shape(self):
        state = random.getstate()
        try:
            random.seed(16)
            consumer = self.by_source[("GET", "/resources/{resource_id}")]
            lengths = set()
            for _ in range(100):
                candidate = sample_sequence(consumer, self.by_source)
                lengths.add(len(candidate))
                if len(candidate) == 2:
                    self.assertEqual(candidate[0]["path"], "/resources")
                    self.assertEqual(candidate[1]["path_params"]["resource_id"],
                                     response_reference(0, ("result", "id")))
                mutated = mutate_sequence(candidate, candidate, self.by_source)
                self.assertIn(len(mutated), (1, 2))
                if len(mutated) == 2:
                    self.assertTrue(0 <= mutated[0]["json"]["value"] <= 20)
            self.assertEqual(lengths, {1, 2})
        finally:
            random.setstate(state)

    def test_reference_uses_requested_earlier_response(self):
        candidate = [
            {"method": "POST", "path": "/resources", "params": {},
             "json": {"value": 5}},
            {"method": "POST", "path": "/resources", "params": {},
             "json": {"value": 7}},
            {"method": "GET", "path": "/resources/{resource_id}", "params": {},
             "path_params": {"resource_id": response_reference(1, ("result", "id"))}},
        ]
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            response, payload = execute_candidate(
                candidate, BASE_URL, reset_path="/__reset"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["action_results"][1]["result"]["id"], 2)
        self.assertEqual(payload["result"]["value"], 7)
        self.assertEqual(payload["branch_distances"]["create_resource:eq:1"],
                         {"true": 0, "false": 0})

    def test_dependency_is_inferred_from_openapi_response_schema(self):
        inferred = infer_dependencies(self.by_source.values())
        self.assertEqual(inferred[("GET", "/resources/{resource_id}")], [
            Dependency(("POST", "/resources"), ("result", "id"),
                       ("GET", "/resources/{resource_id}"), "path", ("resource_id",))
        ])
        self.assertEqual(inferred[("POST", "/orders")], [
            Dependency(("GET", "/catalog"), ("result", "product_id"),
                       ("POST", "/orders"), "json", ("product_id",))
        ])
        self.assertEqual(inferred[("GET", "/orders/{order_id}")], [
            Dependency(("POST", "/orders"), ("result", "order_id"),
                       ("GET", "/orders/{order_id}"), "path", ("order_id",))
        ])
        self.assertEqual({link.input_path for link in inferred[("POST", "/checkout")]},
                         {("product_id",), ("order_id",)})
        self.assertEqual(inferred[("POST", "/shipments")], [
            Dependency(("POST", "/checkout"), ("result", "receipt_id"),
                       ("POST", "/shipments"), "json", ("receipt_id",))
        ])
        self.assertEqual(len(inferred), 5)

    def test_inference_requires_matching_collection_and_typed_response(self):
        document = {
            "paths": {
                "/widgets": {"post": {"responses": {"201": {"content": {
                    "application/json": {"schema": {"type": "object", "properties": {
                        "id": {"type": "integer"}}}}
                }}}}},
                "/widgets/{widget_id}": {"get": {"parameters": [{
                    "name": "widget_id", "in": "path", "required": True,
                    "schema": {"type": "integer"}
                }]}},
                "/gadgets/{gadget_id}": {"get": {"parameters": [{
                    "name": "gadget_id", "in": "path", "required": True,
                    "schema": {"type": "integer"}
                }]}},
            }
        }
        operations = parse_operations(document)
        inferred = infer_dependencies(operations)
        self.assertEqual(inferred[("GET", "/widgets/{widget_id}")][0].response_path,
                         ("id",))
        self.assertNotIn(("GET", "/gadgets/{gadget_id}"), inferred)
        for operation in operations:
            if operation["method"] == "POST":
                operation.pop("response_schemas")
        self.assertEqual(infer_dependencies(operations), {})

    def test_get_post_json_binding_is_executed_and_survives_mutation(self):
        consumer = self.by_source[("POST", "/orders")]
        links = infer_dependencies(self.by_source.values())
        state = random.getstate()
        try:
            random.seed(42)
            candidate = next(
                item for _ in range(20)
                if len(item := sample_sequence(consumer, self.by_source, links)) == 2
            )
            reference = response_reference(0, ("result", "product_id"))
            self.assertEqual(candidate[0]["path"], "/catalog")
            self.assertEqual(candidate[1]["json"]["product_id"], reference)
            values = []
            for _ in range(50):
                mutated = mutate_sequence(candidate, candidate, self.by_source,
                                          dependencies=links)
                self.assertTrue(validate_sequence(mutated))
                if len(mutated) == 2:
                    values.append(mutated[1]["json"]["product_id"])
            self.assertIn(reference, values)
            self.assertTrue(any(isinstance(value, int) for value in values))
            with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
                response, payload = execute_candidate(candidate, BASE_URL,
                                                      reset_path="/__reset")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(payload["action_results"][0]["result"], {"product_id": 7})
            self.assertEqual(payload["result"], {"order_id": 1, "accepted": True})
            self.assertEqual(payload["branch_distances"]["create_order:eq:1"]["true"], 0)
        finally:
            random.setstate(state)

    def test_exact_name_links_can_target_query_and_header(self):
        document = {"paths": {
            "/lookup": {"get": {"responses": {"200": {"content": {
                "application/json": {"schema": {"type": "object", "properties": {
                    "token": {"type": "string"}}}}
            }}}}},
            "/submit": {"post": {"parameters": [
                {"name": "token", "in": "query", "schema": {"type": "string"}},
                {"name": "token", "in": "header", "schema": {"type": "string"}},
            ]}},
        }}
        links = infer_dependencies(parse_operations(document))[("POST", "/submit")]
        self.assertEqual({link.input_location for link in links}, {"query", "header"})
        self.assertTrue(all(link.producer == ("GET", "/lookup") for link in links))


if __name__ == "__main__":
    unittest.main()
