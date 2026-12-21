"""Free sampling, free structure mutations and negative testing (plan step B1)."""

import random
import unittest
from unittest.mock import patch

from src.representation.candidates import schema_violations, violate_action
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.representation.sequences import (
    LEGACY_OPTIONS, SequenceOptions, apply_negative_testing, infer_dependencies,
    insert_action, mutate_sequence, remove_action, replace_action, response_reference,
    sample_candidate, sample_free_sequence, swap_prefix_actions, validate_sequence,
)
from examples.fastapi_demo.api import app
from tests.asgi_client import request_through_asgi


BASE_URL = "http://127.0.0.1:8000"


class FreeSequenceTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {(item["method"], item["path"]): item for item in operations}
        self.links = infer_dependencies(operations)
        self.catalog = {"method": "GET", "path": "/catalog", "params": {}}
        self.order = {"method": "POST", "path": "/orders", "params": {},
                      "json": {"product_id": 3}}

    def test_free_sampling_uses_many_operations_and_binds_producers(self):
        random.seed(4)
        samples = [sample_free_sequence(self.by_source, self.links, max_actions=4)
                   for _ in range(300)]
        self.assertTrue(all(1 <= len(sample) <= 4 and validate_sequence(sample)
                            for sample in samples))
        self.assertEqual({len(sample) for sample in samples}, {1, 2, 3, 4})
        self.assertEqual({action["path"] for sample in samples for action in sample},
                         {item["path"] for item in self.by_source.values()})
        # A free order placed after a catalog call takes its product id from it.
        self.assertTrue(any(
            later["path"] == "/orders" and later["json"]["product_id"] ==
            response_reference(index, ("result", "product_id"))
            for sample in samples for index, earlier in enumerate(sample)
            if earlier["path"] == "/catalog" for later in sample[index + 1:]
        ))

    def test_smart_sampling_probability_selects_templates(self):
        target = self.by_source[("POST", "/shipments")]
        random.seed(5)
        templates = [sample_candidate(target, self.by_source, self.links,
                                      SequenceOptions(smart_sampling=1, negative_rate=0))
                     for _ in range(50)]
        self.assertTrue(all(sample[-1]["path"] == "/shipments" for sample in templates))
        free = [sample_candidate(target, self.by_source, self.links,
                                 SequenceOptions(smart_sampling=0, negative_rate=0))
                for _ in range(200)]
        self.assertLess(sum(sample[-1]["path"] == "/shipments" for sample in free), 100)

    def test_insert_any_action_shifts_references_and_binds(self):
        chain = [self.catalog, {**self.order, "json": {
            "product_id": response_reference(0, ("result", "product_id"))}}]
        result = insert_action(chain, 0, {"method": "GET", "path": "/transform",
                                          "params": {"x": 1}}, self.links)
        self.assertEqual([action["path"] for action in result],
                         ["/transform", "/catalog", "/orders"])
        self.assertEqual(result[2]["json"]["product_id"],
                         response_reference(1, ("result", "product_id")))
        appended = insert_action([self.catalog], 1, self.order, self.links)
        self.assertEqual(appended[1]["json"]["product_id"],
                         response_reference(0, ("result", "product_id")))

    def test_replace_and_remove_last_action_keep_references_valid(self):
        random.seed(6)
        chain = [self.catalog, {**self.order, "json": {
            "product_id": response_reference(0, ("result", "product_id"))}}]
        replaced = replace_action(chain, 0, {"method": "GET", "path": "/transform",
                                             "params": {"x": 2}},
                                  self.by_source, self.links)
        self.assertEqual([action["path"] for action in replaced], ["/transform", "/orders"])
        self.assertIsInstance(replaced[1]["json"]["product_id"], int)
        with self.assertRaises(ValueError):
            remove_action(chain, 1, self.by_source)
        self.assertEqual(remove_action(chain, 1, self.by_source, allow_last=True),
                         [self.catalog])
        with self.assertRaises(ValueError):
            remove_action([self.catalog], 0, self.by_source, allow_last=True)
        swapped = swap_prefix_actions([self.order, self.catalog], 0, allow_last=True)
        self.assertEqual([action["path"] for action in swapped], ["/catalog", "/orders"])

    def test_free_structure_mutation_changes_operations_and_length(self):
        random.seed(7)
        options = SequenceOptions(max_actions=4, negative_rate=0)
        current = [self.catalog]
        paths, lengths = set(), set()
        for _ in range(300):
            current = mutate_sequence(current, current, self.by_source,
                                      dependencies=self.links, max_actions=4,
                                      options=options)
            self.assertTrue(validate_sequence(current))
            paths.update(action["path"] for action in current)
            lengths.add(len(current))
        self.assertGreaterEqual(len(paths), 8)
        self.assertEqual(lengths, {1, 2, 3, 4})

    def test_legacy_options_draw_the_same_random_numbers(self):
        chain = [self.catalog, self.order]
        random.seed(8)
        old = [mutate_sequence(chain, chain, self.by_source, dependencies=self.links)
               for _ in range(50)]
        random.seed(8)
        legacy = [mutate_sequence(chain, chain, self.by_source, dependencies=self.links,
                                  options=LEGACY_OPTIONS) for _ in range(50)]
        self.assertEqual(old, legacy)


class NegativeTestingTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {(item["method"], item["path"]): item for item in operations}

    def test_schema_violations(self):
        names = dict(schema_violations({"type": "integer", "minimum": 0, "maximum": 100},
                                       in_body=True))
        self.assertEqual(names, {"type": "not-a-number", "below_minimum": -1,
                                 "above_maximum": 101})
        self.assertEqual(dict(schema_violations({"type": "string", "format": "email",
                                                 "minLength": 2, "maxLength": 4},
                                                in_body=False)),
                         {"too_short": "x", "too_long": "xxxxx", "format": "not-an-email"})
        self.assertEqual(schema_violations({"enum": ["a", "b"]}, in_body=False),
                         [("enum", "__not_in_enum__")])
        self.assertEqual(schema_violations({"type": "string"}, in_body=False), [])

    def test_violations_never_touch_bound_fields(self):
        random.seed(9)
        action = {"method": "POST", "path": "/orders", "params": {},
                  "json": {"product_id": response_reference(0, ("result", "product_id"))}}
        for _ in range(30):
            broken, description = violate_action(action, self.by_source[("POST", "/orders")])
            if description is not None:
                self.assertEqual(description, "json:missing")
                self.assertNotIn("json", broken)

    def test_negative_actions_reach_validation_answers(self):
        random.seed(10)
        candidate = [{"method": "GET", "path": "/calculate", "params": {"x": 5}}]
        broken = apply_negative_testing(candidate, self.by_source, rate=1.0)
        self.assertNotEqual(broken, candidate)
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            response, payload = execute_candidate(broken, BASE_URL)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(payload["action_statuses"], [422])
        self.assertEqual(payload["branch_distances"], {})
        self.assertEqual(apply_negative_testing(candidate, self.by_source, rate=0), candidate)

    def test_value_mutation_tolerates_references_and_wrong_types(self):
        from src.representation.candidates import _mutate_value
        reference = response_reference(0, ("result", "email"))
        random.seed(11)
        for schema in ({"type": "string"}, {"type": "array", "items": {"type": "integer"}},
                       {"type": "object", "properties": {"a": {"type": "string"}}}):
            for value in (reference, 7, None):
                mutated = _mutate_value(value, None, schema, 0, 100)
                self.assertNotEqual(mutated, reference)

    def test_chain_stops_when_a_failed_producer_breaks_a_reference(self):
        chain = [{"method": "POST", "path": "/orders", "params": {}, "json": {}},
                 {"method": "GET", "path": "/orders/{order_id}", "params": {},
                  "path_params": {"order_id": response_reference(0, ("result", "order_id"))}}]
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            response, payload = execute_candidate(chain, BASE_URL, reset_path="/__reset")
        self.assertEqual(payload["action_statuses"], [422])
        self.assertEqual(payload["stopped_at"], 1)
        self.assertIn("KeyError", payload["stopped_reason"])


if __name__ == "__main__":
    unittest.main()


class CrossoverTests(unittest.TestCase):
    def test_tails_are_swapped_and_references_repaired(self):
        from examples.fastapi_demo.api import app
        from src.sut.openapi_reader import parse_operations
        from src.representation.sequences import crossover, response_reference, validate_sequence
        operations = parse_operations(app.openapi())
        by_source = {(op["method"], op["path"]): op for op in operations}
        catalog = {"method": "GET", "path": "/catalog", "params": {}}
        order = {"method": "POST", "path": "/orders", "params": {},
                 "json": {"product_id": response_reference(0, ["result", "product_id"])}}
        calculate = {"method": "GET", "path": "/calculate", "params": {"x": 3}}
        first = [catalog, order]
        late_order = dict(order, json={"product_id": response_reference(
            2, ["result", "product_id"])})
        second = [calculate, calculate, catalog, late_order]
        random.seed(1)
        for _ in range(200):
            for child in crossover(first, second, by_source, max_actions=4):
                validate_sequence(child)
                self.assertTrue(1 <= len(child) <= 4)
                for index, action in enumerate(child):
                    product = action.get("json", {}).get("product_id")
                    if isinstance(product, dict):
                        # Bound only to a /catalog that is still before it.
                        producer = product["$response"]["action"]
                        self.assertLess(producer, index)
                        self.assertEqual(child[producer]["path"], "/catalog")
