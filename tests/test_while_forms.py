import unittest

from src.instrumentation import (
    get_branch_distances,
    instrument_comparisons,
    reset_branch_distances,
)


@instrument_comparisons
def loop_with_control(count):
    steps = 0
    while steps < count:
        steps += 1
        if steps == 1:
            continue
        if steps == 2:
            break
    else:
        return "completed", steps
    return "stopped", steps


@instrument_comparisons
def loop_with_return(count):
    while count > 0:
        return "early"
    return "none"


class WhileFormTests(unittest.TestCase):
    def test_zero_and_nonzero_iterations_preserve_control_flow(self):
        for count, expected_result, expected_distance in (
            (0, ("completed", 0), {"true": 1, "false": 0}),
            (1, ("completed", 1), {"true": 0, "false": 1}),
            (2, ("stopped", 2), {"true": 0, "false": 1}),
        ):
            with self.subTest(count=count):
                reset_branch_distances()
                self.assertEqual(loop_with_control(count), expected_result)
                self.assertEqual(
                    get_branch_distances()["loop_with_control:while:1"],
                    expected_distance,
                )

    def test_return_inside_loop_still_records_entry(self):
        reset_branch_distances()
        self.assertEqual(loop_with_return(1), "early")
        self.assertEqual(
            get_branch_distances()["loop_with_return:while:1"],
            {"true": 0, "false": 1},
        )

        reset_branch_distances()
        self.assertEqual(loop_with_return(0), "none")
        self.assertEqual(
            get_branch_distances()["loop_with_return:while:1"],
            {"true": 1, "false": 0},
        )


if __name__ == "__main__":
    unittest.main()
