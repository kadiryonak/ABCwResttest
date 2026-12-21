"""The search can target a branch in a function called by the endpoint."""

import random
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from examples.fastapi_demo.api import calculate_endpoint
from src.evaluation.archive import TestArchive
from src.evaluation.execution import fitness_function, random_sampling
from src.algorithms import ABC
from src.evaluation.targets import branch_target


class FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class MultifunctionSearchTests(unittest.TestCase):
    def test_abc_finds_nested_branch_in_called_function(self):
        operations = [{
            "method": "GET", "path": "/calculate",
            "parameters": [{"name": "x", "type": "integer"}],
        }]
        archive = TestArchive()
        random_state = random.getstate()
        try:
            random.seed(10)
            with patch(
                "src.evaluation.execution.requests.request",
                side_effect=lambda method, url, params, timeout: FakeResponse(
                    calculate_endpoint(params["x"])
                ),
            ):
                with redirect_stdout(StringIO()):
                    abc = ABC(
                        population_size=10, lower_bound=0, upper_bound=100,
                        fitness_function=lambda candidate: fitness_function(
                            candidate, "http://test", "calculate_bonus:eq:2",
                            True, archive,
                        ),
                        sampling_function=lambda: random_sampling(operations),
                        limit=5,
                    )
                    initial_values = [
                        candidate[0]["params"]["x"] for candidate in abc.population
                    ]
                    best, fitness = abc.run(
                        max_iterations=20, target_fitness=1.0
                    )
        finally:
            random.setstate(random_state)

        self.assertNotIn(64, initial_values)
        self.assertEqual(best[0]["params"]["x"], 64)
        self.assertEqual(fitness, 1.0)
        self.assertIn(branch_target("calculate_bonus:eq:2", True), archive.covered_targets)


if __name__ == "__main__":
    unittest.main()
