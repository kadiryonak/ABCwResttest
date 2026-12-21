import random
import unittest

from src.algorithms.populations import TargetPopulations
from src.evaluation.targets import Target


def target(name):
    return Target("branch", name, True)


A, B = target("a"), target("b")


def test(length):
    return [{"method": "GET", "path": "/x", "params": {"i": i}} for i in range(length)]


class TargetPopulationTests(unittest.TestCase):
    def test_zero_h_is_never_added(self):
        populations = TargetPopulations(size=3)
        self.assertEqual(populations.update(test(1), {A: 0.0}), set())
        self.assertIsNone(populations.sample())

    def test_uncovered_population_keeps_the_best_n_tests(self):
        populations = TargetPopulations(size=2)
        self.assertEqual(populations.update(test(1), {A: 0.2}), {A})
        self.assertEqual(populations.update(test(1), {A: 0.1}), set())   # added, not better
        self.assertEqual(populations.update(test(1), {A: 0.05}), set())  # full, worse
        self.assertEqual(sorted(e.h for e in populations.populations[A]), [0.1, 0.2])
        self.assertEqual(populations.update(test(1), {A: 0.15}), set())  # replaces 0.1
        self.assertEqual(sorted(e.h for e in populations.populations[A]), [0.15, 0.2])
        self.assertEqual(populations.update(test(1), {A: 0.5}), {A})

    def test_covered_population_shrinks_to_the_shortest_test(self):
        populations = TargetPopulations(size=3)
        populations.update(test(1), {A: 0.3})
        self.assertEqual(populations.update(test(3), {A: 1.0}), {A})
        self.assertEqual(len(populations.populations[A]), 1)
        self.assertEqual(populations.update(test(4), {A: 1.0}), set())
        self.assertEqual(populations.update(test(2), {A: 1.0}), {A})
        self.assertEqual(populations.populations[A][0].length, 2)
        # Same length, more targets covered.
        self.assertEqual(populations.update(test(2), {A: 1.0, B: 1.0}), {A, B})
        self.assertEqual(populations.update(test(1), {A: 0.9}), set())
        self.assertTrue(populations.is_covered(A))

    def test_feedback_directed_sampling_prefers_the_lowest_counter(self):
        random.seed(0)
        populations = TargetPopulations(size=3)
        populations.update(test(1), {A: 0.2, B: 0.2})
        first, _ = populations.sample()
        second, _ = populations.sample()
        self.assertNotEqual(first, second)            # both start at 0
        populations.sample()
        populations.update(test(1), {A: 0.6})          # A improves: c_A = 0
        self.assertEqual(populations.counters[A], 0)
        self.assertEqual(populations.sample()[0], A)
        # Covered targets are never sampled.
        populations.update(test(1), {A: 1.0})
        self.assertEqual({populations.sample()[0] for _ in range(5)}, {B})

    def test_shrinking_n_drops_the_worst_tests(self):
        populations = TargetPopulations(size=3)
        for h in (0.1, 0.3, 0.2):
            populations.update(test(1), {A: h})
        populations.set_size(1)
        self.assertEqual([e.h for e in populations.populations[A]], [0.3])
