import asyncio
import unittest

from src.instrumentation import (
    get_branch_distances,
    instrument_comparisons,
    reset_branch_distances,
)


@instrument_comparisons
def collect_comprehensions(count):
    list_values = [item for item in range(count)]
    set_values = {item for item in range(count)}
    dict_values = {item: item + 1 for item in range(count)}
    generator_values = (item for item in range(count))
    return list_values, set_values, dict_values, list(generator_values)


@instrument_comparisons
def collect_filtered(count):
    return [item for item in range(count) if item == 2]


@instrument_comparisons
def collect_nested(count):
    return [(outer, inner) for outer in range(count) for inner in range(outer)]


async def async_values(count):
    for item in range(count):
        yield item


@instrument_comparisons
async def collect_async_for(count):
    values = []
    async for item in async_values(count):
        values.append(item)
    return values


@instrument_comparisons
async def collect_async_comprehension(count):
    return [item async for item in async_values(count)]


@instrument_comparisons
async def async_for_with_else(count):
    async for item in async_values(count):
        if item == 1:
            break
    else:
        return "else"
    return "break"


class LoopFormTests(unittest.TestCase):
    def test_list_set_dict_and_generator_comprehensions(self):
        self.assertEqual(
            collect_comprehensions.__branch_ids__,
            tuple(f"collect_comprehensions:comp_for:{number}" for number in range(1, 5)),
        )

        for count, expected_distance in ((0, {"true": 1, "false": 0}),
                                         (2, {"true": 0, "false": 1})):
            with self.subTest(count=count):
                reset_branch_distances()
                values = collect_comprehensions(count)
                self.assertEqual(values[0], list(range(count)))
                self.assertEqual(values[1], set(range(count)))
                self.assertEqual(values[2], {item: item + 1 for item in range(count)})
                self.assertEqual(values[3], list(range(count)))
                self.assertEqual(
                    list(get_branch_distances().values()),
                    [expected_distance] * 4,
                )

    def test_comprehension_filter_runs_only_after_entry(self):
        self.assertEqual(
            collect_filtered.__branch_prerequisites__["collect_filtered:eq:2"],
            (("collect_filtered:comp_for:1", True),),
        )

        reset_branch_distances()
        self.assertEqual(collect_filtered(0), [])
        self.assertNotIn("collect_filtered:eq:2", get_branch_distances())

        reset_branch_distances()
        self.assertEqual(collect_filtered(3), [2])
        self.assertEqual(
            get_branch_distances()["collect_filtered:eq:2"],
            {"true": 0, "false": 0},
        )

    def test_nested_comprehension_records_each_loop(self):
        self.assertEqual(
            collect_nested.__branch_prerequisites__["collect_nested:comp_for:2"],
            (("collect_nested:comp_for:1", True),),
        )

        reset_branch_distances()
        self.assertEqual(collect_nested(0), [])
        self.assertNotIn("collect_nested:comp_for:2", get_branch_distances())

        reset_branch_distances()
        self.assertEqual(collect_nested(2), [(1, 0)])
        self.assertEqual(
            get_branch_distances()["collect_nested:comp_for:2"],
            {"true": 0, "false": 0},
        )

    def test_async_for_and_async_comprehension(self):
        for function, branch_id in (
            (collect_async_for, "collect_async_for:async_for:1"),
            (collect_async_comprehension, "collect_async_comprehension:async_comp_for:1"),
        ):
            for count, expected_distance in ((0, {"true": 1, "false": 0}),
                                             (2, {"true": 0, "false": 1})):
                with self.subTest(function=function.__name__, count=count):
                    reset_branch_distances()
                    self.assertEqual(asyncio.run(function(count)), list(range(count)))
                    self.assertEqual(
                        get_branch_distances()[branch_id], expected_distance
                    )

    def test_async_tasks_keep_separate_measurements(self):
        async def worker(count):
            reset_branch_distances()
            await collect_async_for(count)
            return get_branch_distances()["collect_async_for:async_for:1"]

        async def run_workers():
            return await asyncio.gather(worker(0), worker(2))

        self.assertEqual(
            asyncio.run(run_workers()),
            [{"true": 1, "false": 0}, {"true": 0, "false": 1}],
        )

    def test_async_for_else_follows_break_semantics(self):
        reset_branch_distances()
        self.assertEqual(asyncio.run(async_for_with_else(0)), "else")
        self.assertEqual(
            get_branch_distances()["async_for_with_else:for_else:3"]["true"],
            0,
        )
        reset_branch_distances()
        self.assertEqual(asyncio.run(async_for_with_else(2)), "break")
        self.assertEqual(
            get_branch_distances()["async_for_with_else:for_else:3"]["false"],
            0,
        )


if __name__ == "__main__":
    unittest.main()
