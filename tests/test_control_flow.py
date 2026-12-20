import unittest

from src.instrumentation import (
    get_branch_distances,
    instrument_comparisons,
    reset_branch_distances,
)


@instrument_comparisons
def matched(value):
    match value:
        case 0:
            return "zero"
        case int() if value > 1:
            return "positive"
        case _:
            return "other"


@instrument_comparisons
def handled(value):
    try:
        if value == 0:
            raise ValueError()
        if value == 1:
            raise TypeError()
    except ValueError:
        return "value"
    except TypeError:
        return "type"
    else:
        return "clean"


@instrument_comparisons
def for_with_else(count):
    for item in range(count):
        if item == 1:
            break
    else:
        return "else"
    return "break"


@instrument_comparisons
def while_with_else(count):
    item = 0
    while item < count:
        item += 1
        if item == 2:
            break
    else:
        return "else"
    return "break"


@instrument_comparisons
def handled_group():
    caught = []
    try:
        raise ExceptionGroup("group", [ValueError(), TypeError()])
    except* ValueError:
        caught.append("value")
    except* TypeError:
        caught.append("type")
    return caught


class ControlFlowTests(unittest.TestCase):
    def test_match_cases_and_guard(self):
        for value, result, chosen in (
            (0, "zero", "matched:match_case:1"),
            (2, "positive", "matched:match_case:2"),
            (-1, "other", "matched:match_case:4"),
        ):
            with self.subTest(value=value):
                reset_branch_distances()
                self.assertEqual(matched(value), result)
                self.assertEqual(get_branch_distances()[chosen]["true"], 0)

    def test_exception_handlers_and_else(self):
        for value, result, selected in (
            (0, "value", "handled:except:3"),
            (1, "type", "handled:except:4"),
            (2, "clean", "handled:try_else:5"),
        ):
            with self.subTest(value=value):
                reset_branch_distances()
                self.assertEqual(handled(value), result)
                self.assertEqual(get_branch_distances()[selected]["true"], 0)

    def test_for_and_while_else_follow_break_semantics(self):
        for function, branch_id in (
            (for_with_else, "for_with_else:for_else:3"),
            (while_with_else, "while_with_else:while_else:4"),
        ):
            reset_branch_distances()
            self.assertEqual(function(0), "else")
            self.assertEqual(get_branch_distances()[branch_id]["true"], 0)
            reset_branch_distances()
            self.assertEqual(function(2), "break")
            self.assertEqual(get_branch_distances()[branch_id]["false"], 0)

    def test_exception_group_can_select_multiple_handlers(self):
        reset_branch_distances()
        self.assertEqual(handled_group(), ["value", "type"])
        distances = get_branch_distances()
        self.assertEqual(distances["handled_group:except:1"]["true"], 0)
        self.assertEqual(distances["handled_group:except:2"]["true"], 0)


if __name__ == "__main__":
    unittest.main()
