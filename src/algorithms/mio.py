"""MIO, Many Independent Objective (Arcuri 2018), the EvoMaster algorithm.

Algorithm 1 of the EvoMaster paper (Arcuri 2019, TOSEM), with the settings
EvoMaster uses for REST (Zhang et al. 2021): population size per target
n = 10, probability of random sampling Pr = 0.5, start of focused search
F = 0.5 (half the budget).

* Each step, with probability Pr a new random test is sampled; otherwise a
  test is sampled from the per-target populations (feedback-directed
  sampling, ``TargetPopulations``) and mutated.
* Every evaluated test is offered to every target's population.
* Parameter control: until F, n, Pr and the number of mutations m move
  linearly from their start values (10, 0.5, 1) to the focused values
  (1, 0, ``max_mutations``); after F they stay there.
* A sampled test is mutated m times in a row, each mutant evaluated; a mutant
  that improves some population becomes the next starting point ((1+1) EA
  style). The m schedule (1 to 10) is our reading of the MIO paper.
"""

import random

from .base import SearchAlgorithm
from .populations import TargetPopulations


class MIO(SearchAlgorithm):
    name = "mio"
    default_population_size = 10      # n: tests per target population
    default_limit = None

    def __init__(self, *args, random_sampling=0.5, focused_start=0.5, max_mutations=10,
                 **kwargs):
        super().__init__(*args, **kwargs)
        self.start_size = self.population_size
        self.start_random_sampling = random_sampling
        self.focused_start = focused_start
        self.max_mutations = max_mutations
        self.populations = TargetPopulations(self.start_size)

    def parameters(self):
        """``(n, Pr, m)`` at the current point of the budget."""
        used = self.budget_used()
        if used >= self.focused_start:
            return 1, 0.0, self.max_mutations
        fraction = used / self.focused_start
        size = round(self.start_size + (1 - self.start_size) * fraction)
        sampling = self.start_random_sampling * (1 - fraction)
        mutations = round(1 + (self.max_mutations - 1) * fraction)
        return size, sampling, mutations

    def _evaluate(self, candidate, phase):
        heuristics = self.evaluate(candidate, phase)["heuristics"]
        return self.populations.update(candidate, heuristics)

    def _peer(self, target, entry):
        population = self.populations.populations[target]
        others = [other for other in population if other is not entry]
        return random.choice(others).candidate if others else entry.candidate

    def _search(self):
        while True:
            self.iterations += 1
            for _ in range(50):
                size, sampling, mutations = self.parameters()
                self.populations.set_size(size)
                if random.random() < sampling or not self.populations.sampleable():
                    self.focus = None
                    self._evaluate(self.sample(None), "sample")
                    continue
                target, entry = self.populations.sample()
                self.focus = target
                current = entry.candidate
                for _ in range(mutations):
                    mutant = self.mutate(current, self._peer(target, entry))
                    if self._evaluate(mutant, "mutate"):
                        current = mutant
            self.report()
