import unittest

from src.instrumentation import (
    get_branch_distances,
    instrument_comparisons,
    reset_branch_distances,
)


@instrument_comparisons
def combined(x):
    if x > 10 and x < 20:
        return "middle"
    if x < 0 or x > 30:
        return "outside"
    if not x == 15:
        return "other"
    return "fifteen"


_calls = []


def middle(value):
    _calls.append("middle")
    return value


def upper():
    _calls.append("upper")
    return 10


@instrument_comparisons
def chained(x):
    return 0 < middle(x) < upper()


@instrument_comparisons
def other_conditions(x):
    membership = x in (1, 2)
    absence = x not in (1, 2)
    identity = x is None
    difference = x is not None
    if x:
        selected = 1
    else:
        selected = 0
    label = "yes" if membership else "no"
    return membership, absence, identity, difference, selected, label


@instrument_comparisons
def asserted(x):
    assert x > 0
    return x


class ConditionTests(unittest.TestCase):
    def test_and_or_not_preserve_short_circuit(self):
        reset_branch_distances()
        self.assertEqual(combined(5), "other")
        distances = get_branch_distances()
        self.assertEqual(distances["combined:gt:2"], {"true": 6, "false": 0})
        self.assertNotIn("combined:lt:3", distances)
        self.assertEqual(
            combined.__branch_prerequisites__["combined:lt:3"],
            (("combined:gt:2", True),),
        )

        reset_branch_distances()
        self.assertEqual(combined(15), "middle")
        self.assertEqual(get_branch_distances()["combined:and:1"],
                         {"true": 0, "false": 1})

        reset_branch_distances()
        self.assertEqual(combined(31), "outside")
        self.assertEqual(get_branch_distances()["combined:or:4"],
                         {"true": 0, "false": 1})

    def test_chain_evaluates_operands_once(self):
        _calls.clear()
        reset_branch_distances()
        self.assertTrue(chained(5))
        self.assertEqual(_calls, ["middle", "upper"])
        self.assertEqual(get_branch_distances()["chained:chain:1"]["true"], 0)

        _calls.clear()
        reset_branch_distances()
        self.assertFalse(chained(-1))
        self.assertEqual(_calls, ["middle"])
        self.assertNotIn("chained:lt:3", get_branch_distances())

    def test_membership_identity_truthiness_and_ternary(self):
        reset_branch_distances()
        self.assertEqual(other_conditions(None),
                         (False, True, True, False, 0, "no"))
        distances = get_branch_distances()
        self.assertEqual(distances["other_conditions:is:3"]["true"], 0)
        self.assertEqual(distances["other_conditions:truthy:5"]["false"], 0)

        reset_branch_distances()
        self.assertEqual(other_conditions(1),
                         (True, False, False, True, 1, "yes"))
        self.assertEqual(get_branch_distances()["other_conditions:in:1"]["true"], 0)

    def test_assert_condition_is_measured(self):
        reset_branch_distances()
        self.assertEqual(asserted(2), 2)
        self.assertEqual(get_branch_distances()["asserted:gt:1"]["true"], 0)
        reset_branch_distances()
        with self.assertRaises(AssertionError):
            asserted(0)
        self.assertEqual(get_branch_distances()["asserted:gt:1"]["false"], 0)


if __name__ == "__main__":
    unittest.main()
