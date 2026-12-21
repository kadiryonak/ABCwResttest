"""Every registered algorithm runs under the same conditions."""

import unittest


from src.algorithms import ALGORITHMS, ALIASES, algorithm
from tests.test_benchmark import _wsgi_run, coverage_at


class AlgorithmRegistryTests(unittest.TestCase):
    def test_names_and_aliases(self):
        self.assertIs(algorithm("abc"), ALGORITHMS["abc_archive"])
        self.assertEqual(ALIASES, {"abc": "abc_archive"})
        with self.assertRaises(ValueError):
            algorithm("nope")
        for name, cls in ALGORITHMS.items():
            self.assertEqual(cls.name, name)


class EqualConditionsTests(unittest.TestCase):
    BUDGET = 300

    @classmethod
    def setUpClass(cls):
        cls.runs = {name: _wsgi_run(name, seed=2, budget=cls.BUDGET) for name in ALGORITHMS}

    def test_every_algorithm_respects_the_budget_and_finds_targets(self):
        for name, result in self.runs.items():
            self.assertLessEqual(result.http_counter.sent, self.BUDGET, name)
            self.assertTrue(result.last_search.budget_exhausted, name)
            self.assertGreaterEqual(len(result.archive.covered_targets), 15, name)

    def test_every_algorithm_starts_the_search_from_the_same_state(self):
        # Discovery and dependency probes come before the search and use the
        # same seed, so every algorithm starts with the same spent budget and
        # the same coverage.
        starts = {name: result.last_search.start_requests for name, result in self.runs.items()}
        self.assertEqual(len(set(starts.values())), 1, starts)
        start = next(iter(starts.values()))
        covered = {name: coverage_at(result.archive.trace, start)
                   for name, result in self.runs.items()}
        self.assertEqual(len(set(covered.values())), 1, covered)
