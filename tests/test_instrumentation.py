import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from examples.fastapi_demo.api import calculate_endpoint
from src.instrumentation import (
    get_branch_catalog,
    get_branch_distances,
    get_branch_prerequisites,
    instrument_comparisons,
    reset_branch_distances,
)
from src.evaluation.execution import fitness_function


@instrument_comparisons
def compare_with_ten(x):
    return (
        x == 10,
        x != 10,
        x < 10,
        x <= 10,
        x > 10,
        x >= 10,
    )


@instrument_comparisons
def additional_rule(x):
    """A new instrumented function requiring no API catalog edits."""
    return x == 7


class InstrumentationTests(unittest.TestCase):
    def test_catalog_registers_executed_functions_per_request(self):
        reset_branch_distances()
        self.assertEqual(get_branch_catalog(), ())

        self.assertTrue(additional_rule(7))
        self.assertEqual(get_branch_catalog(), ("additional_rule:eq:1",))
        self.assertEqual(get_branch_prerequisites(), {"additional_rule:eq:1": ()})

        response = calculate_endpoint(64)
        self.assertNotIn("additional_rule:eq:1", response["branch_catalog"])
        self.assertIn("calculate_bonus:eq:2", response["branch_catalog"])
        self.assertEqual(get_branch_catalog(), response["branch_catalog"])

    def test_all_simple_comparison_distances(self):
        expected = {
            9: ((False, True, True, True, False, False),
                [(1, 0), (0, 1), (0, 1), (0, 2), (2, 0), (1, 0)]),
            10: ((True, False, False, True, False, True),
                 [(0, 1), (1, 0), (1, 0), (0, 1), (1, 0), (0, 1)]),
            11: ((False, True, False, False, True, True),
                 [(1, 0), (0, 1), (2, 0), (1, 0), (0, 1), (0, 2)]),
        }
        for x, (outcomes, distances) in expected.items():
            with self.subTest(x=x):
                reset_branch_distances()
                self.assertEqual(compare_with_ten(x), outcomes)
                self.assertEqual(
                    list(get_branch_distances().values()),
                    [{"true": true, "false": false} for true, false in distances],
                )

    def test_api_reports_each_branch_separately(self):
        response = calculate_endpoint(89)
        self.assertEqual(response["result"], 4600)
        self.assertEqual(
            response["branch_catalog"],
            (
                "calculate:eq:1", "calculate:eq:2", "calculate:gt:3",
                "calculate:eq:4", "calculate:for:5", "calculate:eq:6",
                "calculate:while:7", "calculate:gt:8", "calculate:eq:9",
                "calculate:and:10", "calculate:gt:11", "calculate:lt:12",
                "calculate:chain:13", "calculate:lt:14", "calculate:lt:15",
                "calculate:match_case:16", "calculate:match_case:17",
                "calculate:gt:18", "calculate:match_case:19",
                "calculate:eq:20", "calculate:eq:21", "calculate:except:22",
                "calculate:except:23", "calculate:try_else:24",
                "calculate_bonus:gt:1", "calculate_bonus:eq:2",
            ),
        )
        self.assertEqual(
            response["branch_distances"],
            {
                "calculate:eq:1": {"true": 39, "false": 0},
                "calculate:eq:2": {"true": 14, "false": 0},
                "calculate:gt:3": {"true": 2, "false": 0},
                "calculate:for:5": {"true": 0, "false": 1},
                "calculate:eq:6": {"true": 59, "false": 0},
                "calculate:while:7": {"true": 0, "false": 1},
                "calculate:gt:8": {"true": 0, "false": 0},
                "calculate:eq:9": {"true": 0, "false": 0},
                "calculate:and:10": {"true": 1, "false": 0},
                "calculate:gt:11": {"true": 0, "false": 79},
                "calculate:lt:12": {"true": 70, "false": 0},
                "calculate:chain:13": {"true": 56, "false": 0},
                "calculate:lt:14": {"true": 0, "false": 59},
                "calculate:lt:15": {"true": 56, "false": 0},
                "calculate:match_case:16": {"true": 1, "false": 0},
                "calculate:match_case:17": {"true": 1, "false": 0},
                "calculate:match_case:19": {"true": 0, "false": 1},
                "calculate:eq:20": {"true": 49, "false": 0},
                "calculate:eq:21": {"true": 48, "false": 0},
                "calculate:except:22": {"true": 1, "false": 0},
                "calculate:except:23": {"true": 1, "false": 0},
                "calculate:try_else:24": {"true": 0, "false": 1},
                "calculate_bonus:gt:1": {"true": 0, "false": 29},
                "calculate_bonus:eq:2": {"true": 25, "false": 0},
            },
        )
        nested = calculate_endpoint(91)["branch_distances"]
        self.assertEqual(nested["calculate:gt:3"], {"true": 0, "false": 1})
        self.assertEqual(nested["calculate:eq:4"], {"true": 4, "false": 0})
        self.assertEqual(
            calculate_endpoint(95)["branch_distances"]["calculate:eq:4"],
            {"true": 0, "false": 1},
        )

    def test_called_function_records_its_own_nested_branch(self):
        below = calculate_endpoint(60)
        self.assertEqual(below["branch_distances"]["calculate_bonus:gt:1"]["true"], 1)
        self.assertNotIn("calculate_bonus:eq:2", below["branch_distances"])
        self.assertEqual(
            below["branch_prerequisites"]["calculate_bonus:eq:2"],
            (("calculate_bonus:gt:1", True),),
        )

        at_target = calculate_endpoint(64)
        self.assertEqual(at_target["result"], 6200)
        self.assertEqual(at_target["branch_distances"]["calculate_bonus:eq:2"]["true"], 0)
        self.assertIn("calculate:eq:1", at_target["branch_distances"])

    def test_fitness_selects_requested_outcome(self):
        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(91)

        candidate = [
            {"method": "GET", "path": "/calculate", "params": {"x": 91}}
        ]
        with patch("src.evaluation.execution.requests.request", return_value=FakeResponse()):
            with redirect_stdout(StringIO()):
                true_fitness = fitness_function(
                    candidate, "http://test", "calculate:gt:3", True
                )
                false_fitness = fitness_function(
                    candidate, "http://test", "calculate:gt:3", False
                )
        self.assertEqual(true_fitness, 1.0)
        self.assertEqual(false_fitness, 0.5)

    def test_nested_target_uses_outer_guard_until_reached(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, x):
                self.x = x

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(self.x)

        scores = []
        with patch(
            "src.evaluation.execution.requests.request",
            side_effect=lambda method, url, params, timeout: FakeResponse(params["x"]),
        ):
            with redirect_stdout(StringIO()):
                for x in (89, 91, 95):
                    candidate = [
                        {"method": "GET", "path": "/calculate", "params": {"x": x}}
                    ]
                    scores.append(
                        fitness_function(
                            candidate, "http://test", "calculate:eq:4", True
                        )
                    )

        self.assertAlmostEqual(scores[0], 1 / 6)
        self.assertAlmostEqual(scores[1], 0.6)
        self.assertEqual(scores[2], 1.0)

    def test_sut_combined_condition_short_circuits_and_guides_search(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, x):
                self.x = x

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(self.x)

        self.assertNotIn("calculate:lt:12", calculate_endpoint(5)["branch_distances"])
        self.assertEqual(
            calculate_endpoint(5)["branch_prerequisites"]["calculate:lt:12"],
            (("calculate:gt:11", True),),
        )

        scores = []
        with patch(
            "src.evaluation.execution.requests.request",
            side_effect=lambda method, url, params, timeout: FakeResponse(params["x"]),
        ):
            with redirect_stdout(StringIO()):
                for x in (5, 25, 15):
                    candidate = [
                        {"method": "GET", "path": "/calculate", "params": {"x": x}}
                    ]
                    scores.append(fitness_function(
                        candidate, "http://test", "calculate:lt:12", True
                    ))

        self.assertAlmostEqual(scores[0], 0.5 / 7)
        self.assertAlmostEqual(scores[1], 0.5 + 0.5 / 7)
        self.assertEqual(scores[2], 1.0)

    def test_sut_chained_condition_guides_second_link(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, x):
                self.x = x

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(self.x)

        self.assertNotIn("calculate:lt:15", calculate_endpoint(30)["branch_distances"])
        self.assertEqual(
            calculate_endpoint(30)["branch_prerequisites"]["calculate:lt:15"],
            (("calculate:lt:14", True),),
        )

        scores = []
        with patch(
            "src.evaluation.execution.requests.request",
            side_effect=lambda method, url, params, timeout: FakeResponse(params["x"]),
        ):
            with redirect_stdout(StringIO()):
                for x in (30, 40, 32):
                    candidate = [
                        {"method": "GET", "path": "/calculate", "params": {"x": x}}
                    ]
                    scores.append(fitness_function(
                        candidate, "http://test", "calculate:lt:15", True
                    ))

        self.assertEqual(scores[0], 0.25)
        self.assertEqual(scores[1], 0.5 + 0.5 / 8)
        self.assertEqual(scores[2], 1.0)

    def test_sut_match_cases_and_guard(self):
        zero_case = calculate_endpoint(5)["branch_distances"]
        self.assertEqual(zero_case["calculate:match_case:16"]["true"], 0)
        self.assertNotIn("calculate:gt:18", zero_case)

        guarded_out = calculate_endpoint(1)["branch_distances"]
        self.assertEqual(guarded_out["calculate:gt:18"]["false"], 0)
        self.assertEqual(guarded_out["calculate:match_case:19"]["true"], 0)

        guarded_in = calculate_endpoint(81)["branch_distances"]
        self.assertEqual(guarded_in["calculate:gt:18"]["true"], 0)
        self.assertEqual(guarded_in["calculate:match_case:17"]["true"], 0)

    def test_sut_exception_handlers_else_and_finally(self):
        value_path = calculate_endpoint(40)
        self.assertEqual(value_path["result"], 3600)
        self.assertEqual(
            value_path["branch_distances"]["calculate:except:22"]["true"], 0
        )
        self.assertNotIn("calculate:eq:21", value_path["branch_distances"])

        type_path = calculate_endpoint(41)
        self.assertEqual(type_path["result"], 3900)
        self.assertEqual(
            type_path["branch_distances"]["calculate:except:23"]["true"], 0
        )

        clean_path = calculate_endpoint(3)
        self.assertEqual(clean_path["result"], 4000)
        self.assertEqual(
            clean_path["branch_distances"]["calculate:try_else:24"]["true"], 0
        )

    def test_loop_comparisons_accumulate_both_outcomes(self):
        for_loop = calculate_endpoint(30)["branch_distances"]
        self.assertEqual(for_loop["calculate:for:5"], {"true": 0, "false": 1})
        self.assertEqual(for_loop["calculate:eq:6"], {"true": 0, "false": 0})

        while_loop = calculate_endpoint(60)["branch_distances"]
        self.assertEqual(while_loop["calculate:while:7"], {"true": 0, "false": 1})
        self.assertEqual(while_loop["calculate:gt:8"], {"true": 0, "false": 0})
        self.assertEqual(while_loop["calculate:eq:9"], {"true": 0, "false": 0})

        zero = calculate_endpoint(0)["branch_distances"]
        self.assertEqual(zero["calculate:for:5"], {"true": 1, "false": 0})
        self.assertNotIn("calculate:eq:6", zero)
        self.assertEqual(zero["calculate:while:7"], {"true": 1, "false": 0})
        self.assertEqual(zero["calculate:gt:8"], {"true": 1, "false": 0})
        self.assertNotIn("calculate:eq:9", zero)

    def test_for_body_target_uses_loop_entry_until_reached(self):
        class FakeResponse:
            status_code = 200

            def __init__(self, x):
                self.x = x

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(self.x)

        scores = []
        with patch(
            "src.evaluation.execution.requests.request",
            side_effect=lambda method, url, params, timeout: FakeResponse(params["x"]),
        ):
            with redirect_stdout(StringIO()):
                for x in (0, 1, 30):
                    candidate = [
                        {"method": "GET", "path": "/calculate", "params": {"x": x}}
                    ]
                    scores.append(
                        fitness_function(
                            candidate, "http://test", "calculate:eq:6", True
                        )
                    )

        self.assertEqual(scores[0], 0.25)
        self.assertAlmostEqual(scores[1], 0.5 + 0.5 / 30)
        self.assertEqual(scores[2], 1.0)

    def test_exception_skips_later_condition_without_crashing_search(self):
        class FakeResponse:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return calculate_endpoint(40)

        candidate = [{"method": "GET", "path": "/calculate", "params": {"x": 40}}]
        with patch("src.evaluation.execution.requests.request", return_value=FakeResponse()):
            with redirect_stdout(StringIO()):
                score = fitness_function(candidate, "http://test", "calculate:eq:21", True)

        self.assertEqual(score, 0.0)


if __name__ == "__main__":
    unittest.main()
