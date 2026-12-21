"""Multi-action sequences with two response bindings and structural edits."""

import random
import unittest
from unittest.mock import patch

from examples.fastapi_demo.api import app
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.representation.sequences import (
    infer_dependencies, insert_producer, mutate_sequence, remove_action,
    response_reference, sample_sequence, swap_prefix_actions, validate_sequence,
)
from tests.asgi_client import request_through_asgi


BASE_URL = "http://127.0.0.1:8000"


class SequenceStructureTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {(item["method"], item["path"]): item for item in operations}
        self.links = infer_dependencies(operations)
        self.chain = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": response_reference(0, ("result", "product_id"))}},
            {"method": "POST", "path": "/checkout", "params": {}, "json": {
                "product_id": response_reference(0, ("result", "product_id")),
                "order_id": response_reference(1, ("result", "order_id")),
            }},
        ]

    def test_two_links_feed_one_checkout_and_close_nested_branch(self):
        self.assertTrue(validate_sequence(self.chain))
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            response, payload = execute_candidate(self.chain, BASE_URL,
                                                  reset_path="/__reset")
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["result"] for item in payload["action_results"]], [
            {"product_id": 7}, {"order_id": 1, "accepted": True},
            {"matched": True, "receipt_id": 1},
        ])
        self.assertEqual(payload["branch_distances"]["checkout_order:eq:2"]["true"], 0)

    def test_recursive_sampler_finds_three_action_chain(self):
        state = random.getstate()
        try:
            random.seed(42)
            target = self.by_source[("POST", "/checkout")]
            sequences = [sample_sequence(target, self.by_source, self.links)
                         for _ in range(100)]
            complete = [item for item in sequences if len(item) == 3
                        and [action["path"] for action in item] ==
                        ["/catalog", "/orders", "/checkout"]]
            self.assertTrue(complete)
            self.assertEqual(complete[0][-1]["json"]["product_id"],
                             response_reference(0, ("result", "product_id")))
            self.assertEqual(complete[0][-1]["json"]["order_id"],
                             response_reference(1, ("result", "order_id")))
            self.assertTrue(all(validate_sequence(item) for item in sequences))
        finally:
            random.setstate(state)

    def test_insert_and_remove_reindex_references(self):
        catalog_link = next(link for link in self.links[("POST", "/orders")]
                            if link.producer == ("GET", "/catalog"))
        pair = [
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": 7}},
            {"method": "POST", "path": "/checkout", "params": {},
             "json": {"product_id": 7,
                      "order_id": response_reference(0, ("result", "order_id"))}},
        ]
        inserted = insert_producer(
            pair, 0, catalog_link,
            {"method": "GET", "path": "/catalog", "params": {}}, self.links,
        )
        self.assertEqual(inserted, self.chain)
        removed_first = remove_action(inserted, 0, self.by_source)
        self.assertEqual(removed_first[-1]["json"]["order_id"],
                         response_reference(0, ("result", "order_id")))
        self.assertIsInstance(removed_first[0]["json"]["product_id"], int)
        removed_middle = remove_action(inserted, 1, self.by_source)
        self.assertIsInstance(removed_middle[-1]["json"]["order_id"], int)
        self.assertEqual(removed_middle[-1]["json"]["product_id"],
                         response_reference(0, ("result", "product_id")))
        self.assertTrue(validate_sequence(removed_first))
        self.assertTrue(validate_sequence(removed_middle))
        self.assertEqual(pair[1]["json"]["order_id"],
                         response_reference(0, ("result", "order_id")))

    def test_swap_only_when_reference_order_stays_valid(self):
        independent = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "GET", "path": "/transform", "params": {"x": 17}},
            {"method": "POST", "path": "/checkout", "params": {},
             "json": {"product_id": response_reference(0, ("result", "product_id")),
                      "order_id": 1}},
        ]
        swapped = swap_prefix_actions(independent, 0)
        self.assertEqual(swapped[-1]["json"]["product_id"],
                         response_reference(1, ("result", "product_id")))
        with self.assertRaises(ValueError):
            swap_prefix_actions(self.chain, 0)

    def test_mutation_never_leaves_forward_references(self):
        state = random.getstate()
        try:
            random.seed(10)
            current = self.chain
            lengths = set()
            for _ in range(100):
                current = mutate_sequence(current, self.chain, self.by_source,
                                          dependencies=self.links)
                lengths.add(len(current))
                self.assertTrue(validate_sequence(current))
                self.assertEqual(current[-1]["path"], "/checkout")
            self.assertIn(2, lengths)
            self.assertIn(3, lengths)
        finally:
            random.setstate(state)

    def test_four_action_limit_allows_longer_inferred_chain(self):
        def operation(path, input_name=None, output_name=None):
            item = {"method": "POST", "path": path, "parameters": []}
            if input_name:
                item["request_body"] = {"required": True, "schema": {
                    "type": "object", "properties": {
                        input_name: {"type": "integer"}},
                    "required": [input_name],
                }}
            if output_name:
                item["response_schemas"] = {"200": {"type": "object",
                    "properties": {"result": {"type": "object", "properties": {
                        output_name: {"type": "integer"}}}}}}
            return item

        operations = [operation("/a", output_name="a_id"),
                      operation("/b", "a_id", "b_id"),
                      operation("/c", "b_id", "c_id"),
                      operation("/d", "c_id")]
        by_source = {(item["method"], item["path"]): item for item in operations}
        links = infer_dependencies(operations)
        state = random.getstate()
        try:
            random.seed(42)
            candidates = [sample_sequence(operations[-1], by_source, links,
                                          max_actions=4) for _ in range(50)]
            complete = next(item for item in candidates if len(item) == 4)
            self.assertEqual([action["path"] for action in complete],
                             ["/a", "/b", "/c", "/d"])
            self.assertEqual(complete[-1]["json"]["c_id"],
                             response_reference(2, ("result", "c_id")))
            for _ in range(50):
                complete = mutate_sequence(complete, complete, by_source,
                                           dependencies=links, max_actions=4)
                self.assertLessEqual(len(complete), 4)
                self.assertTrue(validate_sequence(complete))
            with self.assertRaises(ValueError):
                sample_sequence(operations[-1], by_source, links, max_actions=0)
        finally:
            random.setstate(state)

    def test_value_mutation_targets_free_fields_in_bound_chain(self):
        """Bound or input-less calls must not absorb most value mutations."""
        chain = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": response_reference(0, ("result", "product_id"))}},
            {"method": "POST", "path": "/checkout", "params": {}, "json": {
                "product_id": response_reference(0, ("result", "product_id")),
                "order_id": response_reference(1, ("result", "order_id"))}},
            {"method": "POST", "path": "/shipments", "params": {}, "json": {
                "receipt_id": response_reference(2, ("result", "receipt_id")),
                "weight": 27}},
        ]
        state = random.getstate()
        try:
            random.seed(0)
            weight_changes = unchanged = 0
            for _ in range(500):
                peer = [dict(chain[-1], json={"receipt_id": 5, "weight": 90})]
                mutated = mutate_sequence(chain, peer, self.by_source,
                                          dependencies=self.links, max_actions=4)
                validate_sequence(mutated)
                if mutated == chain:
                    unchanged += 1
                elif len(mutated) == 4 and mutated[-1]["json"]["weight"] != 27:
                    weight_changes += 1
        finally:
            random.setstate(state)
        self.assertGreater(weight_changes, 250)
        self.assertLess(unchanged, 100)


if __name__ == "__main__":
    unittest.main()
