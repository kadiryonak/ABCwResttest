"""One ABC search over every target with the per-target archive (plan step C2).

A fake evaluator replaces HTTP: a test is a list of integers, and target
``t<k>`` gets ``h = 1 / (1 + |x - k|)`` from the closest value ``x`` in it.
"""

import random
import unittest

from src.evaluation.archive import TestArchive
from src.algorithms import ArchiveABC, FocusSelector, FoodSource
from src.algorithms import RandomFocusSearch as ArchiveRandomSearch
from src.evaluation.budget import RequestCounter
from src.evaluation.targets import line_target


GOALS = {line_target(f"t{k}"): k for k in (3, 40, 77)}


class FakeSut:
    """Evaluates integer tests into an archive, one 'request' per value."""

    def __init__(self, archive, counter):
        self.archive = archive
        self.counter = counter
        self.calls = 0

    def __call__(self, candidate):
        self.counter.ensure(len(candidate))
        for _ in candidate:
            self.counter.record_attempt()
        self.calls += 1
        heuristics = {target: 1 / (1 + min(abs(x - k) for x in candidate))
                      for target, k in GOALS.items()}
        improved = self.archive.record(
            candidate, {}, heuristics=heuristics,
            covered_targets={target for target, h in heuristics.items() if h == 1})
        return {"heuristics": heuristics, "improved": improved,
                "action_statuses": [200] * len(candidate)}


def sample(focus):
    return [random.randint(0, 100)]


def mutate(candidate, peer):
    result = list(candidate)
    index = random.randrange(len(result))
    result[index] = min(100, max(0, result[index] + random.choice((-3, -1, 1, 3))))
    if len(result) > 1 and random.random() < 0.2:
        result.pop(random.randrange(len(result)))
    return result


def _search(search_class, budget, **options):
    archive = TestArchive()
    archive.add_targets(GOALS)
    counter = RequestCounter(limit=budget)
    sut = FakeSut(archive, counter)
    search = search_class(archive, evaluate=sut, sample=sample, mutate=mutate,
                          population_size=6, limit=3, request_counter=counter,
                          log=lambda *_: None, **options)
    return search, archive, counter, sut


class FocusSelectorTests(unittest.TestCase):
    def test_lowest_counter_and_approached_targets_first(self):
        archive = TestArchive()
        archive.add_targets(GOALS)
        selector = FocusSelector(archive)
        archive.record([1], {},
                       heuristics={line_target("t3"): 0.3, line_target("t40"): 0.1})
        random.seed(1)
        self.assertIn(selector.choose(), {line_target("t3"), line_target("t40")})
        selector.update(line_target("t3"), improved=set())
        self.assertEqual(selector.choose(), line_target("t40"))
        selector.update(line_target("t40"), improved=set())
        selector.update(line_target("t40"), improved=set())
        self.assertEqual(selector.choose(), line_target("t3"))
        # Progress resets a counter.
        selector.update(line_target("t40"), improved={line_target("t40")})
        self.assertEqual(selector.counters[line_target("t40")], 0)


class ArchiveABCTests(unittest.TestCase):
    def test_colony_covers_every_target_and_stops(self):
        random.seed(2)
        search, archive, counter, _ = _search(ArchiveABC, budget=5000,
                                              stop_when_covered=True)
        search.run()
        self.assertEqual(archive.uncovered_targets, set())
        self.assertFalse(search.budget_exhausted)
        self.assertLess(counter.sent, 5000)

    def test_colony_explores_after_covering_known_targets(self):
        random.seed(2)
        search, archive, counter, _ = _search(ArchiveABC, budget=800)
        search.run()
        self.assertEqual(archive.uncovered_targets, set())
        self.assertTrue(search.budget_exhausted)
        self.assertTrue(search.exploring)
        self.assertIsNone(search.focus)
        self.assertEqual({len(test) for test in archive.shortest_tests().values()}, {1})

    def test_budget_ends_the_search(self):
        random.seed(3)
        search, archive, counter, _ = _search(ArchiveABC, budget=20)
        search.run()
        self.assertTrue(search.budget_exhausted)
        self.assertLessEqual(counter.sent, 20)

    def test_focus_change_costs_no_evaluation_and_seeds_archive_best(self):
        random.seed(4)
        search, archive, _, sut = _search(ArchiveABC, budget=1000)
        search.focus = line_target("t3")
        search.sources = [FoodSource([50], {line_target("t40"): 1 / 11})
                          for _ in range(search.population_size)]
        archive.record([39], {},
                       heuristics={line_target("t40"): 0.5})
        search.stale = search.patience
        search.selector.counters[line_target("t3")] = 5
        search._maybe_change_focus()
        self.assertEqual(search.focus, line_target("t40"))
        self.assertEqual(sut.calls, 0)
        self.assertEqual(sum(source.fitness(search.focus) == 0.5
                             for source in search.sources), 1)

    def test_source_without_signal_is_replaced_by_a_fresh_sample(self):
        random.seed(5)
        sampled = []

        def counting_sample(focus):
            sampled.append(focus)
            return [focus_value]

        focus_value = GOALS[line_target("t77")]
        search, archive, _, _ = _search(ArchiveABC, budget=1000)
        search.sample = counting_sample
        search.focus = line_target("t77")
        search.sources = [FoodSource([10], {}), FoodSource([70], {line_target("t77"): 0.125})]
        search._try_neighbour(0, "employed")
        self.assertEqual(sampled, [line_target("t77")])
        self.assertEqual(search.sources[0].candidate, [77])

    def test_same_value_with_fewer_actions_is_accepted(self):
        random.seed(6)
        search, _, _, _ = _search(ArchiveABC, budget=1000, zero_source="mutate")
        target = line_target("t40")
        search.focus = target
        search.mutate = lambda candidate, peer: candidate[:1]
        search.sources = [FoodSource([38, 90], {target: 1 / 3}), FoodSource([5], {})]
        search._try_neighbour(0, "employed")
        self.assertEqual(search.sources[0].candidate, [38])
        self.assertEqual(search.sources[0].trials, 0)

    def test_random_search_shares_focus_and_stopping(self):
        random.seed(7)
        search, archive, _, _ = _search(ArchiveRandomSearch, budget=3000)
        search.run()
        self.assertGreater(len(archive.covered_targets), 0)


if __name__ == "__main__":
    unittest.main()
