"""HTTP request accounting and search termination at a fixed budget."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from src.evaluation.budget import RequestBudgetExceeded, RequestCounter
from src.evaluation.execution import execute_candidate
from src.algorithms import ABC


class BudgetTests(unittest.TestCase):
    def test_candidate_is_rejected_before_any_partial_http_sequence(self):
        counter = RequestCounter(limit=2)
        candidate = [
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "GET", "path": "/catalog", "params": {}},
        ]
        with patch("src.evaluation.execution.requests.request") as send:
            with self.assertRaises(RequestBudgetExceeded):
                execute_candidate(candidate, "http://127.0.0.1:8000",
                                  reset_path="/__reset", request_counter=counter)
        send.assert_not_called()
        self.assertEqual(counter.sent, 0)

    def test_abc_returns_best_observed_candidate_when_budget_ends(self):
        counter = RequestCounter(limit=3)
        next_value = iter((1, 2, 3, 4))

        def sample():
            return [{"method": "GET", "path": "/example",
                     "params": {"x": next(next_value)}}]

        def evaluate(candidate):
            counter.record_attempt()
            return candidate[0]["params"]["x"] / 10

        with redirect_stdout(StringIO()):
            search = ABC(population_size=4, lower_bound=0, upper_bound=10,
                         fitness_function=evaluate, sampling_function=sample,
                         limit=5)
            best, fitness = search.run(max_iterations=10)
        self.assertTrue(search.budget_exhausted)
        self.assertEqual(counter.sent, 3)
        self.assertEqual(best[0]["params"]["x"], 3)
        self.assertEqual(fitness, 0.3)


if __name__ == "__main__":
    unittest.main()
