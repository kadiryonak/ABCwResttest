import unittest
from contextlib import redirect_stdout
from io import StringIO

from src.algorithms import ABC


class SearchTests(unittest.TestCase):
    def test_search_continues_when_all_initial_candidates_are_unreached(self):
        with redirect_stdout(StringIO()):
            abc = ABC(
                population_size=4, lower_bound=0, upper_bound=10,
                fitness_function=lambda candidate: 0.0,
                sampling_function=lambda: [{
                    "method": "GET", "path": "/example", "params": {"value": 2},
                }],
                limit=2,
            )
            best, fitness = abc.run(max_iterations=1)
        self.assertEqual(best[0]["params"]["value"], 2)
        self.assertEqual(fitness, 0.0)


if __name__ == "__main__":
    unittest.main()
