"""One search over all targets, guided by the per-target archive (plan step C2).

The earlier loop ran a separate ABC search for each branch target in turn,
each from a fresh population and each target only once. Here one colony
spends the whole HTTP budget on every target kind (branch, line, status):

* The colony works on one *focus target* at a time. A food source's fitness
  is its test's heuristic value ``h`` for the focus (``src/evaluation/heuristics.py``).
  Every source remembers ``h`` of its test for all targets, so changing the
  focus costs no HTTP request.
* ``FocusSelector`` uses feedback-directed counters (DABC-HS): a target's
  counter grows with every evaluation spent on it without progress and drops
  to zero when any test improves it. The next focus is the uncovered target
  with the lowest counter; targets already approached (``h > 0``) go first.
  The colony changes focus when the focus is covered or after ``patience``
  evaluations without progress on it, so a hard target is set aside and
  revisited later instead of abandoned.
* On a new focus the archived best test of that target replaces the weakest
  source, so the population always holds the best known start.
* Employed and onlooker bees mutate sources and keep a mutant when it raises
  ``h`` of the focus, or reaches the same ``h`` (> 0) with fewer HTTP actions.
  A scout replaces a source exhausted after ``limit`` failed trials, from the
  archived best test of the focus (mutated) or a fresh sample.
* Every executed test goes to the archive, so progress on any target counts.
  The search runs until the budget ends. With every known target covered it
  keeps exploring (no focus, fresh samples), because some targets only appear
  when observed: undocumented status classes and 5xx faults.
"""

import random

from .base import FocusedSearch, FoodSource


class ArchiveABC(FocusedSearch):
    """Our archive-guided ABC (C2).

    ``zero_source`` decides what a bee does with a source whose test gives
    no signal on the focus (``h = 0``): ``"sample"`` abandons it at once for a
    fresh sample aimed at the focus (default), ``"archive"`` mutates the
    archived best test of the focus instead, ``"mutate"`` mutates it anyway.
    """

    name = "abc_archive"

    def __init__(self, *args, scout_from_archive=0.5, zero_source="sample", **kwargs):
        super().__init__(*args, **kwargs)
        self.scout_from_archive = scout_from_archive
        self.zero_source = zero_source
        self.sources = []

    def _fresh_source(self, phase):
        entry = self.archive.best_entry(self.focus)
        if entry is not None and self.sources and random.random() < self.scout_from_archive:
            candidate = self.mutate(entry[0], random.choice(self.sources).candidate)
        else:
            candidate = self.sample(self.focus)
        return FoodSource(candidate, self.evaluate(candidate, phase)["heuristics"])

    def _seed_from_archive(self):
        """Put the archived best test of a new focus in place of the weakest source."""
        entry = self.archive.best_entry(self.focus)
        if entry is None:
            return
        weakest = min(range(len(self.sources)),
                      key=lambda i: self.sources[i].fitness(self.focus))
        if self.sources[weakest].fitness(self.focus) < entry[1].get(self.focus, 0.0):
            self.sources[weakest] = FoodSource(*entry)

    def _maybe_change_focus(self):
        if self.change_focus_if_needed():
            self._seed_from_archive()

    def _try_neighbour(self, index, phase):
        self._maybe_change_focus()
        source = self.sources[index]
        peer = random.choice([other for position, other in enumerate(self.sources)
                              if position != index])
        start = source.candidate
        if source.fitness(self.focus) == 0 and self.zero_source == "sample":
            mutant = self.sample(self.focus)
        else:
            if source.fitness(self.focus) == 0 and self.zero_source == "archive":
                # No signal on the focus: work from its archived best test.
                entry = self.archive.best_entry(self.focus)
                if entry is not None:
                    start = entry[0]
            mutant = self.mutate(start, peer.candidate)
        heuristics = self.evaluate(mutant, phase)["heuristics"]
        old, new = source.fitness(self.focus), heuristics.get(self.focus, 0.0)
        if new > old or (new == old > 0 and len(mutant) < len(source.candidate)):
            self.sources[index] = FoodSource(mutant, heuristics)
        else:
            source.trials += 1

    def _search(self):
        while len(self.sources) < self.population_size:
            self.sources.append(self._fresh_source("initial"))
        while True:
            self.iterations += 1
            for index in range(self.population_size):
                self._try_neighbour(index, "employed")

            for _ in range(self.population_size):
                self._maybe_change_focus()
                weights = [source.fitness(self.focus) for source in self.sources]
                if sum(weights) <= 0:
                    weights = [1] * self.population_size
                index = random.choices(range(self.population_size), weights=weights)[0]
                self._try_neighbour(index, "onlooker")

            index = max(range(self.population_size), key=lambda i: self.sources[i].trials)
            if self.sources[index].trials >= self.limit:
                self._maybe_change_focus()
                self.sources[index] = self._fresh_source("scout")
            self.report()
