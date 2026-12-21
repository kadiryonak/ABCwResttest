"""Rebinding and frozen chain handling (src/sampling)."""

import random
import unittest

from examples.fastapi_demo.api import app
from src.sut.openapi_reader import parse_operations
from src.sampling import FrozenChains, RebindingChains, chain_strategy, has_references
from src.representation.sequences import SequenceOptions, infer_dependencies, response_reference


def _references(candidate):
    from src.representation.sequences import _visit_references
    found = []
    for index, action in enumerate(candidate):
        _visit_references(action, lambda reference, index=index: found.append(
            (index, reference["action"], tuple(reference["path"]))))
    return found


class ChainStrategyTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {(item["method"], item["path"]): item for item in operations}
        self.links = infer_dependencies(operations)
        self.options = SequenceOptions(max_actions=4, smart_sampling=0.5, negative_rate=0.1)
        self.chain = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": response_reference(0, ("result", "product_id"))}},
            {"method": "POST", "path": "/checkout", "params": {}, "json": {
                "product_id": response_reference(0, ("result", "product_id")),
                "order_id": response_reference(1, ("result", "order_id"))}},
            {"method": "POST", "path": "/shipments", "params": {}, "json": {
                "receipt_id": response_reference(2, ("result", "receipt_id")), "weight": 5}},
        ]

    def strategy(self, mode):
        return chain_strategy(mode, self.by_source, self.links, self.options)

    def test_modes(self):
        self.assertIsInstance(self.strategy("rebind"), RebindingChains)
        self.assertIsInstance(self.strategy("frozen"), FrozenChains)
        with self.assertRaises(ValueError):
            self.strategy("other")
        self.assertTrue(has_references(self.chain))
        self.assertFalse(has_references(self.chain[:1]))

    def test_frozen_chain_keeps_structure_and_bindings(self):
        random.seed(1)
        frozen = self.strategy("frozen")
        current = self.chain
        weights = set()
        for _ in range(300):
            current = frozen.mutate(current, self.chain)
            self.assertEqual([action["path"] for action in current],
                             [action["path"] for action in self.chain])
            self.assertEqual(_references(current), _references(self.chain))
            weights.add(repr(current[3].get("json", {}).get("weight")))
        self.assertGreater(len(weights), 3)   # values still change

    def test_rebinding_chain_changes_structure(self):
        random.seed(2)
        rebind = self.strategy("rebind")
        shapes = {tuple(action["path"] for action in rebind.mutate(self.chain, self.chain))
                  for _ in range(300)}
        self.assertGreater(len(shapes), 5)

    def test_frozen_random_samples_are_independent_requests(self):
        random.seed(3)
        frozen = self.strategy("frozen")
        target = self.by_source[("POST", "/shipments")]
        samples = [frozen.sample(target) for _ in range(300)]
        free = [sample for sample in samples if sample[-1]["path"] != "/shipments"
                or len(sample) == 1]
        self.assertTrue(any(len(sample) > 1 for sample in free))
        self.assertTrue(all(not has_references(sample) for sample in free))
        # Smart sampling still builds the chain.
        self.assertTrue(any(len(sample) == 4 and has_references(sample)
                            for sample in samples))
        # Structural mutation of an unbound test creates no binding.
        current = [{"method": "GET", "path": "/catalog", "params": {}}]
        for _ in range(300):
            current = frozen.mutate(current, current)
            self.assertFalse(has_references(current))


if __name__ == "__main__":
    unittest.main()
