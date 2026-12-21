"""OpenAPI driven sampling, mutation, and request construction."""

import random
import unittest
from unittest.mock import patch

from examples.fastapi_demo.api import app
from src.representation.candidates import mutate_candidate, random_sampling, sample_value
from src.sut.openapi_reader import parse_operations
from examples.fastapi_demo.process import ProcessPayload
from src.evaluation.execution import execute_candidate


class FakeResponse:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return {"branch_distances": {}, "branch_catalog": ()}


class CandidateTests(unittest.TestCase):
    def setUp(self):
        self.operation = next(
            operation for operation in parse_operations(app.openapi())
            if operation["path"] == "/process/{item_id}"
        )

    def assert_valid_process_candidate(self, candidate):
        action = candidate[0]
        self.assertEqual(action["method"], "POST")
        self.assertEqual(action["path"], "/process/{item_id}")
        self.assertTrue(1 <= action["path_params"]["item_id"] <= 10)
        self.assertTrue(0 <= action["params"]["score"] <= 1)
        self.assertIn(action["params"]["mode"], {"basic", "advanced"})
        self.assertIsInstance(action["params"]["enabled"], bool)
        self.assertIn(action["headers"]["x-tier"], {"bronze", "gold"})
        self.assertIn(action["cookies"]["session"], {"cold", "warm"})
        ProcessPayload(**action["json"])

    def test_reader_resolves_nested_body_and_parameter_locations(self):
        locations = {param["in"] for param in self.operation["parameters"]}
        self.assertEqual(locations, {"path", "query", "header", "cookie"})
        body = self.operation["request_body"]
        self.assertTrue(body["required"])
        self.assertEqual(body["schema"]["properties"]["config"]["type"], "object")

    def test_sampling_and_mutation_keep_all_inputs_valid(self):
        state = random.getstate()
        try:
            random.seed(12)
            candidate = random_sampling([self.operation])
            peer = random_sampling([self.operation])
            seen = set()
            for _ in range(100):
                self.assert_valid_process_candidate(candidate)
                seen.add(candidate[0]["path_params"]["item_id"])
                previous = candidate
                candidate = mutate_candidate(candidate, peer, self.operation)
                self.assertIsNot(candidate, previous)
            self.assertGreater(len(seen), 1)
        finally:
            random.setstate(state)

    def test_basic_schema_variants_and_constraints(self):
        state = random.getstate()
        try:
            random.seed(13)
            schemas = (
                {"type": "integer", "minimum": 2, "maximum": 10, "multipleOf": 2},
                {"type": "number", "minimum": 0.1, "maximum": 0.9},
                {"type": "string", "minLength": 3, "maxLength": 5},
                {"type": "array", "items": {"type": "boolean"}, "minItems": 1, "maxItems": 2},
                {"type": "object", "properties": {"flag": {"type": "boolean"}},
                 "required": ["flag"]},
                {"anyOf": [{"type": "null"}, {"type": "string", "minLength": 1}]},
            )
            for _ in range(20):
                integer, number, word, array, obj, nullable = (
                    sample_value(schema) for schema in schemas
                )
                self.assertTrue(2 <= integer <= 10 and integer % 2 == 0)
                self.assertTrue(0.1 <= number <= 0.9)
                self.assertTrue(3 <= len(word) <= 5)
                self.assertTrue(1 <= len(array) <= 2)
                self.assertTrue(all(isinstance(value, bool) for value in array))
                self.assertIsInstance(obj["flag"], bool)
                self.assertTrue(nullable is None or len(nullable) >= 1)
                composed = sample_value({"allOf": [
                    {"type": "object", "properties": {"a": {"type": "boolean"}},
                     "required": ["a"]},
                    {"type": "object", "properties": {"b": {"type": "integer"}},
                     "required": ["b"]},
                ]})
                self.assertIn("a", composed)
                self.assertIn("b", composed)
            for _ in range(20):
                exclusive = sample_value({
                    "type": "integer", "minimum": 2, "exclusiveMinimum": True,
                    "maximum": 10, "exclusiveMaximum": True,
                })
                self.assertTrue(3 <= exclusive <= 9)
                self.assertGreaterEqual(sample_value({
                    "type": "integer", "minimum": 1000,
                }), 1000)
                self.assertLessEqual(sample_value({
                    "type": "integer", "maximum": -100,
                }), -100)
                peer = [{"method": "GET", "path": "/", "params": {"value": 6}}]
                operation = {"parameters": [{
                    "name": "value", "in": "query", "required": True,
                    "schema": {"type": "integer", "minimum": 4,
                               "maximum": 6, "multipleOf": 2},
                }]}
                mutated = mutate_candidate(peer, peer, operation)
                self.assertIn(mutated[0]["params"]["value"], {4, 6})
        finally:
            random.setstate(state)

    def test_parameter_refs_and_operation_override(self):
        document = {
            "components": {"parameters": {"Key": {
                "name": "key", "in": "query", "required": True,
                "schema": {"type": "string", "enum": ["a", "b"]},
            }}},
            "paths": {"/items": {
                "parameters": [{"$ref": "#/components/parameters/Key"}],
                "get": {"parameters": [{"name": "key", "in": "query",
                                        "required": True, "schema": {"const": "b"}}]},
            }},
        }
        operations = parse_operations(document)
        self.assertEqual(len(operations[0]["parameters"]), 1)
        self.assertEqual(operations[0]["parameters"][0]["schema"]["const"], "b")
        self.assertEqual(random_sampling(operations)[0]["params"], {"key": "b"})

    def test_request_places_values_in_http_locations(self):
        candidate = [{
            "method": "POST", "path": "/items/{slug}",
            "path_params": {"slug": "a/b"}, "params": {"enabled": True},
            "headers": {"X-Tier": "gold"}, "cookies": {"session": "warm"},
            "json": {"tags": [1, 2]},
        }]
        with patch("src.evaluation.execution.requests.request", return_value=FakeResponse()) as request:
            execute_candidate(candidate, "http://test")
        request.assert_called_once_with(
            method="POST", url="http://test/items/a%2Fb",
            params={"enabled": True}, headers={"X-Tier": "gold"},
            cookies={"session": "warm"}, json={"tags": [1, 2]}, timeout=5,
        )


if __name__ == "__main__":
    unittest.main()
