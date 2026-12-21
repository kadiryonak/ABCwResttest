import unittest
from dataclasses import dataclass

from src.algorithms.dominance import (crowding_distance, dominates, fast_non_dominated_sort,
                                      preference_sorting, reduce_population)


@dataclass
class Individual:
    name: str
    heuristics: dict
    candidate: list = None

    def __post_init__(self):
        self.candidate = self.candidate or [None]


def h(distance):
    # The notes' example uses distances (lower is better); h = 1 / (1 + d).
    return 1 / (1 + distance)


def from_distances(name, t1, t2, t3):
    return Individual(name, {"T1": h(t1), "T2": h(t2), "T3": h(t3)})


TARGETS = ["T1", "T2", "T3"]
# The eight-individual example in docs (paper-dabc-hs, dominance section).
POOL = [from_distances(*row) for row in [
    ("A", 1, 70, 60), ("B", 80, 2, 60), ("C", 90, 50, 1), ("D", 10, 10, 10),
    ("E", 20, 20, 20), ("F", 25, 25, 25), ("G", 30, 30, 30), ("H", 40, 40, 40)]]


class DominanceTests(unittest.TestCase):
    def test_dominance_comparator(self):
        d, e = POOL[3], POOL[4]
        self.assertTrue(dominates(d, e, TARGETS))
        self.assertFalse(dominates(e, d, TARGETS))
        x = from_distances("X", 5, 20, 10)
        y = from_distances("Y", 10, 5, 20)
        self.assertFalse(dominates(x, y, TARGETS))
        self.assertFalse(dominates(y, x, TARGETS))
        self.assertFalse(dominates(d, d, TARGETS))

    def test_preference_sorting_puts_each_targets_best_in_front_zero(self):
        fronts, _ = preference_sorting(POOL, TARGETS, size=4)
        names = [[POOL[i].name for i in front] for front in fronts]
        self.assertEqual(sorted(names[0]), ["A", "B", "C"])
        self.assertEqual(names[1:], [["D"], ["E"], ["F"], ["G"], ["H"]])

    def test_reduce_population_keeps_front_zero_then_next_fronts(self):
        kept = reduce_population(POOL, TARGETS, size=4)
        self.assertEqual(sorted(i.name for i in kept), ["A", "B", "C", "D"])

    def test_crowding_distance_keeps_boundary_individuals(self):
        front = [from_distances(n, *d) for n, d in [
            ("P", (1, 9, 5)), ("Q", (3, 7, 5)), ("R", (5, 5, 5)), ("S", (9, 1, 5))]]
        distance = crowding_distance(front, [0, 1, 2, 3], ["T1", "T2"])
        self.assertEqual(distance[0], float("inf"))
        self.assertEqual(distance[3], float("inf"))
        self.assertLess(distance[1], float("inf"))

    def test_fast_non_dominated_sort_ranks(self):
        fronts = fast_non_dominated_sort(POOL[3:], TARGETS)
        self.assertEqual(fronts, [[0], [1], [2], [3], [4]])

    def test_targets_without_differences_are_ignored(self):
        same = [Individual("a", {"T1": 0.5, "T9": 0.0}), Individual("b", {"T1": 0.4, "T9": 0.0})]
        self.assertTrue(dominates(same[0], same[1], ["T1", "T9"]))
        self.assertEqual(len(reduce_population(same, ["T1", "T9"], 1)), 1)
