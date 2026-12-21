"""Basic ABC for RESTful test suite generation (Sahin and Akay 2021, Algorithm 2).

This is the "normal" ABC the DABC-HS paper starts from and compares with:

* Initialization: PS random food sources (``sample(None)``).
* Employed bees: for every source P_i and a random other source P_r, two
  offspring are made by crossover (probability CR, otherwise copies) and
  then mutated; the better offspring replaces P_i if it is better (greedy
  selection), otherwise the trial counter t_i grows.
* Onlooker bees: p_i = fitness_i / sum(fitness) (Eq. 1); cycling over the
  sources, a source is chosen when ``rand < p_i`` and searched like above,
  until PS onlookers have worked.
* Scout bees: every source with t_i > limit is replaced by a new random one.

Parameters from the paper's tuning (Table 2): PS = 50, limit = 10, CR = 0.5.

The paper does not define the scalar fitness of a test. We use the sum of
its h over all targets (covered targets count 1), a whole-test measure that
needs no focus target. This is our reading, see docs.
"""

import random

from .base import Individual, SearchAlgorithm


class ClassicABC(SearchAlgorithm):
    name = "abc_classic"
    default_population_size = 50
    default_limit = 10

    def __init__(self, *args, crossover=None, crossover_rate=0.5, **kwargs):
        super().__init__(*args, **kwargs)
        self.crossover = crossover          # (first, second) -> (child, child)
        self.crossover_rate = crossover_rate
        self.population = []

    def _new(self, phase):
        candidate = self.sample(None)
        return Individual(candidate, self.evaluate(candidate, phase)["heuristics"])

    def _neighbour(self, index, phase):
        current = self.population[index]
        other = random.choice([source for position, source in enumerate(self.population)
                               if position != index])
        if self.crossover is not None and random.random() < self.crossover_rate:
            first, second = self.crossover(current.candidate, other.candidate)
        else:
            first, second = current.candidate, other.candidate
        offspring = []
        for child, peer in ((first, other.candidate), (second, current.candidate)):
            mutant = self.mutate(child, peer)
            offspring.append(Individual(mutant, self.evaluate(mutant, phase)["heuristics"]))
        best = max(offspring, key=lambda individual: individual.total_h)
        if best.total_h > current.total_h:
            self.population[index] = best
        else:
            current.trials += 1

    def _search(self):
        while len(self.population) < self.population_size:
            self.population.append(self._new("initial"))
        while True:
            self.iterations += 1
            for index in range(self.population_size):
                self._neighbour(index, "employed")

            total = sum(source.total_h for source in self.population)
            probabilities = ([source.total_h / total for source in self.population]
                             if total > 0 else [1 / self.population_size] * self.population_size)
            chosen, index = 0, 0
            while chosen < self.population_size:
                if random.random() < probabilities[index]:
                    chosen += 1
                    self._neighbour(index, "onlooker")
                index = (index + 1) % self.population_size

            for index, source in enumerate(self.population):
                if source.trials > self.limit:
                    self.population[index] = self._new("scout")
            self.report()
