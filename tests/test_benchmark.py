"""Benchmark measurement rules and the random-search baseline."""

import contextlib
import importlib.util
import io
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from benchmark import coverage_at, mann_whitney, requests_to_full_coverage  # noqa: E402
from src.algorithms import PerTargetRandomSearch as RandomSearch  # noqa: E402
from src.evaluation.budget import RequestBudgetExceeded  # noqa: E402
from src.generator import run_generation  # noqa: E402
from src.sut.sut_config import load_config  # noqa: E402
from tests.wsgi_client import make_wsgi_requester  # noqa: E402


WSGI_EXAMPLE = ROOT / "examples" / "wsgi_inventory"


def _wsgi_run(strategy, seed, budget):
    spec = importlib.util.spec_from_file_location("wsgi_bench_app", WSGI_EXAMPLE / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = replace(load_config(WSGI_EXAMPLE / "resttest.json", environ={}),
                     base_url="http://wsgi.test")
    with patch("src.evaluation.execution.requests.request", side_effect=make_wsgi_requester(module.app)), \
            contextlib.redirect_stdout(io.StringIO()):
        return run_generation(config, strategy=strategy, seed=seed, http_budget=budget,
                              log=lambda *_: None)


class StatisticsTests(unittest.TestCase):
    def test_a12_extremes_and_ties(self):
        self.assertEqual(mann_whitney([4, 5, 6], [1, 2, 3])[1], 1.0)
        self.assertEqual(mann_whitney([1, 2, 3], [4, 5, 6])[1], 0.0)
        p_value, a12 = mann_whitney([5, 5, 5], [5, 5, 5])
        self.assertEqual((p_value, a12), (1.0, 0.5))

    def test_mann_whitney_detects_clear_separation(self):
        p_value, a12 = mann_whitney(list(range(10, 20)), list(range(10)))
        self.assertLess(p_value, 0.001)
        self.assertEqual(a12, 1.0)

    def test_trace_readers(self):
        trace = [(3, 2), (10, 5), (40, 8)]
        self.assertEqual(coverage_at(trace, 2), 0)
        self.assertEqual(coverage_at(trace, 10), 5)
        self.assertEqual(coverage_at(trace, 39), 5)
        self.assertEqual(requests_to_full_coverage(trace, 8), 40)
        self.assertIsNone(requests_to_full_coverage(trace, 9))


class BudgetPrefixTests(unittest.TestCase):
    def test_trace_of_long_run_equals_short_budget_run(self):
        """Budget only decides when to stop, so one long run serves all budgets."""
        for strategy in ("abc", "random"):
            long_run = _wsgi_run(strategy, seed=3, budget=400)
            for budget in (30, 60, 100):
                short_run = _wsgi_run(strategy, seed=3, budget=budget)
                self.assertEqual(coverage_at(long_run.archive.trace, budget),
                                 len(short_run.archive.covered_targets),
                                 (strategy, budget))


class RandomSearchTests(unittest.TestCase):
    def test_stops_at_target_and_respects_cap(self):
        calls = []

        def fitness(candidate):
            calls.append(candidate)
            return 1.0 if candidate == 7 else 0.1

        values = iter([1, 2, 7, 9])
        search = RandomSearch(population_size=2, fitness_function=fitness,
                              sampling_function=lambda: next(values))
        self.assertEqual(search.run(max_iterations=3, target_fitness=1.0), (7, 1.0))
        self.assertEqual(len(calls), 3)

        capped = RandomSearch(population_size=2, fitness_function=lambda _: 0.0,
                              sampling_function=lambda: 0)
        capped.run(max_iterations=3, target_fitness=1.0)
        self.assertEqual(capped.evaluation_cap(3), 2 + 3 * 5)

    def test_budget_exhaustion_is_reported(self):
        def fitness(_):
            raise RequestBudgetExceeded("done")

        search = RandomSearch(population_size=2, fitness_function=fitness,
                              sampling_function=lambda: 0)
        with contextlib.redirect_stdout(io.StringIO()):
            search.run(max_iterations=1)
        self.assertTrue(search.budget_exhausted)


if __name__ == "__main__":
    unittest.main()
