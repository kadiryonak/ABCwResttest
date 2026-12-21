"""Baseline search strategies compared against ABC under the same budget."""

from ..evaluation.budget import RequestBudgetExceeded


class RandomSearch:
    """Evaluate fresh samples only; no neighbourhood search, no selection pressure.

    It uses the same sampling function as ABC (dependency-aware sequences), so
    a difference to ABC measures the effect of ABC's mutation and selection,
    not of the candidate representation. Its per-target evaluation cap equals
    ABC's maximum: initial population plus, per iteration, employed and
    onlooker phases and one possible scout.
    """

    def __init__(self, population_size, fitness_function, sampling_function, **_):
        self.population_size = population_size
        self.fitness_function = fitness_function
        self.sampling_function = sampling_function
        self.best_candidate = None
        self.best_fitness = float("-inf")
        self.budget_exhausted = False

    def evaluation_cap(self, max_iterations):
        return self.population_size + max_iterations * (2 * self.population_size + 1)

    def run(self, max_iterations, target_fitness=None):
        for _ in range(self.evaluation_cap(max_iterations)):
            candidate = self.sampling_function()
            try:
                fitness = self.fitness_function(candidate)
            except RequestBudgetExceeded as exc:
                self.budget_exhausted = True
                print(exc)
                break
            if fitness > self.best_fitness:
                self.best_candidate, self.best_fitness = candidate, fitness
            if target_fitness is not None and self.best_fitness >= target_fitness:
                break
        return self.best_candidate, self.best_fitness
