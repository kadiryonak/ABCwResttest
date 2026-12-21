"""Shared plumbing of every search algorithm in this package.

Every algorithm gets the same things from ``run_generation``, which is what
makes a comparison fair:

* ``evaluate(candidate)``: executes the test (reset, HTTP budget, telemetry)
  and records it in the measuring archive; returns the payload with
  ``heuristics`` (``{target: h}`` for every target) and ``improved``.
* ``sample(focus)``: a new test from the same sampling strategy
  (``src/sampling``); ``focus=None`` means any operation.
* ``mutate(candidate, peer)``: the same neighbourhood operators.

Coverage is always measured on the shared ``archive`` (every executed test),
never on an algorithm's own population, so algorithms are compared on what
they executed, not on what they kept.
"""

import random

from ..evaluation.budget import RequestBudgetExceeded
from ..evaluation.targets import BRANCH, TARGET_KINDS, sort_key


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


class SearchAlgorithm:
    """Evaluation, budget, logging and stopping shared by every algorithm.

    Subclasses implement ``_search`` (an endless loop; the HTTP budget ends
    it) and may set ``default_population_size`` and ``default_limit`` to the
    values of their own paper; ``None`` from the caller means "use them".
    """

    name = "search"
    default_population_size = 40
    default_limit = 5

    def __init__(self, archive, evaluate, sample, mutate=None, population_size=None,
                 limit=None, stop_when_covered=False, request_counter=None,
                 log=print, **_):
        self.archive = archive
        self.evaluate_function = evaluate   # candidate -> execute_candidate payload
        self.sample = sample                # focus target (or None) -> candidate
        self.mutate = mutate                # (candidate, peer) -> candidate
        self.population_size = population_size or self.default_population_size
        self.limit = limit or self.default_limit
        self.request_counter = request_counter
        self.log = log
        # Stopping at full coverage of the known targets would miss targets
        # that only appear when observed (undocumented statuses, 5xx faults).
        self.stop_when_covered = stop_when_covered
        self.focus = None                   # only used for logging here
        self.budget_exhausted = False
        self.iterations = 0
        self.focus_changes = 0
        # Budget already spent before the search (discovery, probes).
        self.start_requests = request_counter.sent if request_counter else 0

    def budget_used(self):
        """Fraction of the *search* budget spent so far, in [0, 1]."""
        counter = self.request_counter
        if counter is None or counter.limit is None:
            return 0.0
        total = counter.limit - self.start_requests
        return min(1.0, max(0.0, (counter.sent - self.start_requests) / total)) if total > 0 else 1.0

    def _after_evaluate(self, payload):
        """Hook for subclasses (feedback counters)."""

    def evaluate(self, candidate, phase):
        covered_before = self.archive.covered_targets
        payload = self.evaluate_function(candidate)
        self._after_evaluate(payload)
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

    def _start(self):
        """Hook run once before ``_search``."""

    def run(self):
        try:
            if self.stop_when_covered and not self.archive.uncovered_targets:
                raise AllTargetsCovered
            self._start()
            self._search()
        except RequestBudgetExceeded as exc:
            self.budget_exhausted = True
            self.log(str(exc))
        except AllTargetsCovered:
            self.log("Every known target is covered.")
        self.report()
        return self


class FocusedSearch(SearchAlgorithm):
    """A search working on one focus target at a time (our C2 design).

    ``patience``: evaluations without progress before the focus changes;
    default one ABC iteration (employed + onlooker phases).
    """

    def __init__(self, *args, patience=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.patience = patience or 2 * self.population_size
        self.selector = FocusSelector(self.archive)
        self.exploring = False
        self.stale = 0                      # evaluations on the focus without progress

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

    def _after_evaluate(self, payload):
        improved = payload["improved"]
        self.selector.update(self.focus, improved)
        self.stale = 0 if self.focus in improved else self.stale + 1

    def _start(self):
        self.change_focus_if_needed()


class Individual:
    """A test in an algorithm's population, with its h for every target."""

    def __init__(self, candidate, heuristics):
        self.candidate = candidate
        self.heuristics = heuristics   # {target: h}
        self.trials = 0                # t_i: failed improvement attempts

    @property
    def total_h(self):
        """Scalar fitness of the whole test: the sum of h over all targets."""
        return sum(self.heuristics.values())
