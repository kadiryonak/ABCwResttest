"""Per-target archive populations T_k with feedback-directed sampling.

Used by MIO (Arcuri 2018) and DABC-HS (Sahin and Akay 2021, Section 5.1),
which share these rules. For each target k there is a population T_k of at
most ``n`` tests and a counter c_k:

* a test with h_k = 0 is never added to T_k;
* a test with h_k = 1 covers k: T_k shrinks to one test, replaced later only
  by a shorter test, or one of the same length that covers more targets;
* with 0 < h_k < 1 the test is added while |T_k| < n; when T_k is full it
  replaces the worst test if its h_k is higher;
* c_k grows by one each time a test is sampled from T_k and drops to 0 when
  T_k gets a better test (a higher best h_k, or a shorter covering test);
* ``sample`` takes a random test of the uncovered target with the lowest c_k
  among the non-empty populations (feedback-directed sampling).

This is the algorithm's own memory. Coverage is measured on the shared
``TestArchive``, which records every executed test.
"""

import random
from dataclasses import dataclass

from ..evaluation.targets import sort_key


@dataclass
class Entry:
    candidate: list
    heuristics: dict    # {target: h} of this test
    h: float            # h of the population's target
    covered: int        # targets this test covers (h == 1), for ties

    @property
    def length(self):
        return len(self.candidate)


class TargetPopulations:
    def __init__(self, size=10):
        self.size = size                # n
        self.populations = {}           # target -> [Entry]
        self.counters = {}              # target -> c_k

    def set_size(self, size):
        """Change n (MIO shrinks it); drop the worst tests of larger populations."""
        self.size = max(1, size)
        for target, population in self.populations.items():
            if len(population) > self.size and not self.is_covered(target):
                population.sort(key=lambda entry: (-entry.h, entry.length))
                del population[self.size:]

    def is_covered(self, target):
        population = self.populations.get(target)
        return bool(population) and population[0].h >= 1

    def best_h(self, target):
        population = self.populations.get(target)
        return max((entry.h for entry in population), default=0.0) if population else 0.0

    def update(self, candidate, heuristics):
        """Offer a test to every population; return the targets it improved."""
        covered = sum(1 for h in heuristics.values() if h >= 1)
        improved = set()
        for target, h in heuristics.items():
            if h <= 0:
                continue
            entry = Entry(candidate, heuristics, h, covered)
            population = self.populations.setdefault(target, [])
            if h >= 1:
                if not self.is_covered(target):
                    self.populations[target] = [entry]
                    improved.add(target)
                else:
                    best = population[0]
                    if entry.length < best.length or (
                            entry.length == best.length and covered > best.covered):
                        population[0] = entry
                        improved.add(target)
                continue
            if self.is_covered(target):
                continue
            previous_best = self.best_h(target)
            if len(population) < self.size:
                population.append(entry)
            else:
                worst = min(range(len(population)), key=lambda i: (
                    population[i].h, -population[i].length))
                if h <= population[worst].h:
                    continue
                population[worst] = entry
            if h > previous_best:
                improved.add(target)
        for target in improved:
            self.counters[target] = 0
        return improved

    def sampleable(self):
        """Uncovered targets with a non-empty population."""
        return [target for target, population in self.populations.items()
                if population and not self.is_covered(target)]

    def sample(self):
        """``(target, test)`` from the population with the lowest counter, or None."""
        candidates = self.sampleable()
        if not candidates:
            return None
        lowest = min(self.counters.get(target, 0) for target in candidates)
        target = random.choice(sorted(
            (t for t in candidates if self.counters.get(t, 0) == lowest), key=sort_key))
        self.counters[target] = self.counters.get(target, 0) + 1
        entry = random.choice(self.populations[target])
        return target, entry
