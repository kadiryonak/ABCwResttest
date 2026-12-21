import random
import unittest

from examples.fastapi_demo.api import app
from src.minimization import faults, minimize_suite, minimize_test
from src.sut.openapi_reader import parse_operations
from src.representation.sequences import response_reference
from src.evaluation.targets import Target


def action(path, length_tag=0):
    return {"method": "GET", "path": path, "params": {"tag": length_tag}}


class SuiteMinimizationTests(unittest.TestCase):
    def test_coverage_matrix_example_selects_x3_and_x4(self):
        # Six targets, five tests (the set cover example in docs/dabc-hs-notes.md §17).
        def test(length):
            return [action("/calculate")] * length
        matrix = [
            (test(2), {"T1", "T2"}),
            (test(3), {"T2", "T3"}),
            (test(4), {"T1", "T2", "T3"}),
            (test(3), {"T4", "T5", "T6"}),
            (test(2), {"T5", "T6"}),
        ]
        selection = minimize_suite(matrix)
        self.assertEqual(sorted(selection.indices), [2, 3])
        self.assertTrue(selection.optimal)
        self.assertEqual(sum(len(matrix[i][0]) for i in selection.indices), 7)

    def test_equal_test_counts_prefer_fewer_requests(self):
        matrix = [
            ([action("/a")] * 5, {"A", "B"}),
            ([action("/b")] * 1, {"A"}),
            ([action("/c")] * 1, {"B"}),
            ([action("/d")] * 2, {"C"}),
            ([action("/e")] * 1, {"B", "C"}),
        ]
        selection = minimize_suite(matrix)
        # Two tests are needed; {b, e} costs 2 requests, {a, d} costs 7.
        self.assertEqual(sorted(selection.indices), [1, 4])

    def test_targets_restrict_the_universe_and_empty_input_works(self):
        matrix = [([action("/a")], {"A", "X"}), ([action("/b")], {"B"})]
        self.assertEqual(minimize_suite(matrix, targets={"A"}).indices, [0])
        self.assertEqual(minimize_suite([]).indices, [])

    def test_random_instances_match_brute_force(self):
        from itertools import combinations
        rng = random.Random(3)
        for _ in range(40):
            targets = list(range(rng.randint(3, 8)))
            matrix = [([action("/x")] * rng.randint(1, 4),
                       set(rng.sample(targets, rng.randint(1, len(targets)))))
                      for _ in range(rng.randint(2, 7))]
            universe = set().union(*(covered for _, covered in matrix))
            best = min(
                (len(combo), sum(len(matrix[i][0]) for i in combo))
                for size in range(1, len(matrix) + 1)
                for combo in combinations(range(len(matrix)), size)
                if set().union(*(matrix[i][1] for i in combo)) == universe)
            selection = minimize_suite(matrix)
            self.assertTrue(selection.optimal)
            self.assertEqual((len(selection.indices),
                              sum(len(matrix[i][0]) for i in selection.indices)), best)
            self.assertEqual(set().union(*(matrix[i][1] for i in selection.indices)),
                             universe)

    def test_faults_are_server_error_status_targets(self):
        fault = Target("status", "GET /a", "5xx")
        self.assertEqual(faults({fault, Target("status", "GET /a", "2xx")}), {fault})


class TestCaseMinimizationTests(unittest.TestCase):
    def setUp(self):
        operations = parse_operations(app.openapi())
        self.by_source = {(op["method"], op["path"]): op for op in operations}

    def test_unneeded_requests_are_removed_and_needed_ones_kept(self):
        random.seed(0)
        catalog = {"method": "GET", "path": "/catalog", "params": {}}
        order = {"method": "POST", "path": "/orders", "params": {},
                 "json": {"product_id": response_reference(1, ["result", "product_id"])}}
        calculate = {"method": "GET", "path": "/calculate", "params": {"x": 5}}
        test = [calculate, catalog, order, dict(calculate)]

        def run(candidate):
            # The order target needs /catalog directly before /orders (bound).
            covered = set()
            for index, item in enumerate(candidate):
                product = item.get("json", {}).get("product_id")
                if item["path"] == "/orders" and isinstance(product, dict) \
                        and candidate[product["$response"]["action"]]["path"] == "/catalog":
                    covered.add("order")
            return covered

        smaller, covered = minimize_test(test, {"order"}, run, self.by_source)
        self.assertEqual([item["path"] for item in smaller], ["/catalog", "/orders"])
        self.assertEqual(smaller[1]["json"]["product_id"],
                         response_reference(0, ["result", "product_id"]))
        self.assertEqual(covered, {"order"})

    def test_a_test_that_needs_every_request_is_unchanged(self):
        test = [{"method": "GET", "path": "/calculate", "params": {"x": 1}},
                {"method": "GET", "path": "/calculate", "params": {"x": 2}}]
        smaller, covered = minimize_test(
            test, {"both"}, lambda c: {"both"} if len(c) == 2 else set(), self.by_source)
        self.assertEqual(smaller, test)
        self.assertIsNone(covered)
