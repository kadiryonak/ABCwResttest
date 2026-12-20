"""One search over all targets, guided by the per-target archive (plan step C2).

The earlier loop ran a separate ABC search for each branch target in turn,
each from a fresh population and each target only once. Here one colony
spends the whole HTTP budget on every target kind (branch, line, status):

* The colony works on one *focus target* at a time. A food source's fitness
  is its test's heuristic value ``h`` for the focus (``src/heuristics.py``).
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

from .budget import RequestBudgetExceeded
from .targets import BRANCH, TARGET_KINDS, sort_key


class AllTargetsCovered(Exception):
    """Every known target is covered: nothing left to search for."""


class FocusSelector:
    """Chooses the uncovered target the colony works on."""

    def __init__(self, archive):
        self.archive = archive
        self.counters = {}   # target -> evaluations spent on it without progress

    def choose(self):
        uncovered = self.archive.uncovered_targets
        if not uncovered:
            return None
        reached = [target for target in uncovered if self.archive.heuristic(target) > 0]
        pool = reached or list(uncovered)
        lowest = min(self.counters.get(target, 0) for target in pool)
        # Sorted so a seed gives the same run whatever the hash order of sets.
        return random.choice(sorted(
            (target for target in pool if self.counters.get(target, 0) == lowest),
            key=sort_key))

    def update(self, focus, improved):
        for target in improved:
            self.counters[target] = 0
        if focus is not None and focus not in improved:
            self.counters[focus] = self.counters.get(focus, 0) + 1


class FoodSource:
    def __init__(self, candidate, heuristics):
        self.candidate = candidate
        self.heuristics = heuristics   # {target: h} of this test
        self.trials = 0

    def fitness(self, focus):
        return self.heuristics.get(focus, 0.0)


def _describe(target):
    return f"{target.kind} {target}" if target.kind == BRANCH else str(target)


class _ArchiveSearch:
    """Shared plumbing: focus, evaluation, logging and stopping."""

    def __init__(self, archive, evaluate, sample, mutate=None, population_size=40,
                 limit=5, patience=None, stop_when_covered=False, request_counter=None,
                 log=print, **_):
        self.archive = archive
        self.evaluate_function = evaluate   # candidate -> execute_candidate payload
        self.sample = sample                # focus target -> candidate
        self.mutate = mutate                # (candidate, peer) -> candidate
        self.population_size = population_size
        self.limit = limit
        # Evaluations without progress before the focus changes; default: one
        # ABC iteration (employed + onlooker phases).
        self.patience = patience or 2 * population_size
        self.request_counter = request_counter
        self.log = log
        # Stopping at full coverage of the known targets would miss targets
        # that only appear when observed (undocumented statuses, 5xx faults).
        self.stop_when_covered = stop_when_covered
        self.selector = FocusSelector(archive)
        self.focus = None
        self.exploring = False
        self.stale = 0                      # evaluations on the focus without progress
        self.focus_changes = 0
        self.budget_exhausted = False
        self.iterations = 0

    def change_focus_if_needed(self):
        """Pick a new focus when it is covered or the colony is stuck on it.

        Without uncovered targets the focus is ``None``: the colony explores
        with fresh samples until a new target appears (an undocumented status
        class, a newly reached branch) or the budget ends.
        """
        if (self.focus is not None and self.archive.heuristic(self.focus) < 1
                and self.stale < self.patience):
            return False
        previous = self.focus
        chosen = self.selector.choose()
        if chosen is None:
            if previous is not None or not self.exploring:
                self.log("-- Every known target is covered: exploring for new targets")
            self.focus, self.exploring = None, True
            return False
        self.focus, self.exploring = chosen, False
        self.stale = 0
        self.focus_changes += 1
        self.log(f"-- Focus: {_describe(self.focus)} "
                 f"(best h={self.archive.heuristic(self.focus):.3f}, "
                 f"failed evaluations so far={self.selector.counters.get(self.focus, 0)}"
                 + (f"; previous {previous}" if previous else "") + ")")
        return True

    def evaluate(self, candidate, phase):
        covered_before = self.archive.covered_targets
        payload = self.evaluate_function(candidate)
        improved = payload["improved"]
        self.selector.update(self.focus, improved)
        self.stale = 0 if self.focus in improved else self.stale + 1
        h = payload["heuristics"].get(self.focus, 0.0)
        newly_covered = sorted(self.archive.covered_targets - covered_before, key=sort_key)
        sent = self.request_counter.sent if self.request_counter else "?"
        self.log(f"[{phase}] eval={self.archive.evaluations} requests={sent} "
                 f"actions={len(candidate)} statuses={payload['action_statuses']} "
                 f"h={h:.3f}"
                 + (f" NEW={[str(t) for t in newly_covered]}" if newly_covered else ""))
        if self.stop_when_covered and not self.archive.uncovered_targets:
            raise AllTargetsCovered
        return payload

    def report(self):
        covered = self.archive.covered_targets
        parts = []
        for kind in TARGET_KINDS:
            known = self.archive.targets_of_kind(kind)
            if known:
                parts.append(f"{kind} {len(known & covered)}/{len(known)}")
        sent = self.request_counter.sent if self.request_counter else "?"
        limit = self.request_counter.limit if self.request_counter else "?"
        self.log(f"== Iteration {self.iterations}: covered {', '.join(parts)}; "
                 f"requests {sent}/{limit}; focus changes {self.focus_changes}")

    def run(self):
        try:
            if self.stop_when_covered and not self.archive.uncovered_targets:
                raise AllTargetsCovered
            self.change_focus_if_needed()
            self._search()
        except RequestBudgetExceeded as exc:
            self.budget_exhausted = True
            self.log(str(exc))
        except AllTargetsCovered:
            self.log("Every known target is covered.")
        self.report()
        return self


class ArchiveABC(_ArchiveSearch):
    """``zero_source`` decides what a bee does with a source whose test gives
    no signal on the focus (``h = 0``): ``"sample"`` abandons it at once for a
    fresh sample aimed at the focus (default), ``"archive"`` mutates the
    archived best test of the focus instead, ``"mutate"`` mutates it anyway.
    """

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


class ArchiveRandomSearch(_ArchiveSearch):
    """Fresh samples for the current focus; no mutation and no selection.

    It shares the focus selection with ``ArchiveABC``, so a difference between
    the two measures ABC's mutation and selection.
    """

    def _search(self):
        while True:
            self.iterations += 1
            for _ in range(self.population_size):
                self.change_focus_if_needed()
                self.evaluate(self.sample(self.focus), "random")
            self.report()
