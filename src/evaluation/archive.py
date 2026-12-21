"""Keep evaluated tests, the targets they cover and the best test per target.

Per-target archive (plan step C1, after EvoMaster MIO and DABC-HS): for every
target the archive keeps the best heuristic value ``h`` reached so far and the
test that reached it. Among tests with the same ``h`` the shorter one (fewer
HTTP actions) wins, so a covered target keeps its shortest covering test.
"""

import json
from copy import deepcopy
from typing import NamedTuple

from .targets import STATUS, SERVER_ERROR, branch_targets, covered_branch_targets


class TargetBest(NamedTuple):
    h: float
    length: int      # HTTP actions of the test
    key: str         # the test, see TestArchive._tests


def improves(h, length, best):
    """Does a test with ``h`` and ``length`` beat the archived ``best``?"""
    if best is None:
        return h > 0
    return h > best.h or (h == best.h and h > 0 and length < best.length)


class TestArchive:
    def __init__(self):
        self.evaluations = 0
        self._targets = set()
        self.observed_branch_ids = set()
        self.branch_sources = {}
        self.status_codes = {}   # "METHOD /path" -> exact status codes observed
        self.line_sources = {}   # line id -> (method, path) of the first action reaching it
        self._tests = {}
        self._covered = set()    # union of the tests' covered targets
        self._best = {}          # target -> TargetBest

    @property
    def targets(self):
        """Every target known so far, of every kind."""
        return set(self._targets)

    @property
    def covered_targets(self):
        return set(self._covered)

    @property
    def uncovered_targets(self):
        return self.targets - self.covered_targets

    def add_targets(self, targets):
        """Declare targets known before any test covers them."""
        self._targets.update(targets)

    def record_status(self, operation, code):
        self.status_codes.setdefault(operation, set()).add(int(code))

    @property
    def server_errors(self):
        """Operations that answered with 5xx: likely faults (the HTTP oracle)."""
        return {
            target.name: sorted(code for code in self.status_codes.get(target.name, ())
                                if code >= 500)
            for target in self.covered_targets
            if target.kind == STATUS and target.outcome == SERVER_ERROR
        }

    def heuristic(self, target):
        """Best ``h`` of ``target`` so far (0 when no test came near it)."""
        best = self._best.get(target)
        return best.h if best else 0.0

    def best_test(self, target):
        """The test holding the best ``h`` of ``target`` (shortest if covered)."""
        best = self._best.get(target)
        return deepcopy(self._tests[best.key]["candidate"]) if best else None

    def best_entry(self, target):
        """``(test, {target: h} of that test)`` for the best test of ``target``."""
        best = self._best.get(target)
        if best is None:
            return None
        record = self._tests[best.key]
        return deepcopy(record["candidate"]), dict(record["heuristics"])

    def shortest_tests(self):
        """``{covered target: its shortest covering test}``."""
        return {target: self.best_test(target) for target, best in self._best.items()
                if best.h >= 1}

    def targets_of_kind(self, kind):
        return {target for target in self._targets if target.kind == kind}

    def record(self, candidate, branch_distances, branch_catalog=None,
               branch_sources=None, known_targets=(), covered_targets=(),
               heuristics=None, line_sources=None):
        """Record every evaluation, merging repeated candidates.

        Branch targets are derived from ``branch_distances`` and
        ``branch_catalog``. Targets of other kinds are passed directly:
        ``known_targets`` extends the set of targets to cover and
        ``covered_targets`` lists the ones this candidate covered.
        ``heuristics`` (``{target: h}``) updates the per-target archive.
        Returns the targets whose archived best test this candidate became.
        """
        self.evaluations += 1
        self._targets.update(branch_targets(branch_distances))
        if branch_catalog is not None:
            self._targets.update(branch_targets(branch_catalog))
            for branch_id in branch_catalog:
                source = (branch_sources or {}).get(
                    branch_id, (candidate[0]["method"], candidate[0]["path"])
                )
                self.branch_sources.setdefault(branch_id, source)
        self.observed_branch_ids.update(branch_distances)
        self._targets.update(known_targets)
        self._targets.update(covered_targets)

        key = json.dumps(candidate, sort_keys=True)
        if key not in self._tests:
            self._tests[key] = {"candidate": deepcopy(candidate), "covered": set(),
                                "heuristics": {}}

        covered = self._tests[key]["covered"]
        covered.update(covered_branch_targets(branch_distances))
        covered.update(covered_targets)
        self._covered.update(covered)
        for line_id, source in (line_sources or {}).items():
            self.line_sources.setdefault(line_id, source)

        known = self._tests[key]["heuristics"]
        for target, h in (heuristics or {}).items():
            known[target] = max(h, known.get(target, 0.0))
        improved = set()
        for target, h in (heuristics or {}).items():
            if improves(h, len(candidate), self._best.get(target)):
                self._best[target] = TargetBest(h, len(candidate), key)
                improved.add(target)
        return improved

    def coverage_matrix(self):
        """The minimization archive: ``[(test, covered targets)]`` of every
        executed test that covered something.

        The per-target bests (the search archive) keep one test per target;
        the smallest suite may need tests that are best for no single target,
        so suite minimization reads every test's coverage instead.
        """
        return [(deepcopy(record["candidate"]), frozenset(record["covered"]))
                for record in self._tests.values() if record["covered"]]

    def compact_suite(self):
        """Greedily select tests covering all targets reached so far."""
        remaining = self.covered_targets
        available = list(self._tests.values())
        selected = []

        while remaining:
            best = max(available, key=lambda record: len(record["covered"] & remaining))
            newly_covered = best["covered"] & remaining
            if not newly_covered:
                break
            selected.append(best)
            remaining -= newly_covered
            available.remove(best)

        # Remove tests whose targets are covered by the other selected tests.
        for record in selected.copy():
            other_coverage = {
                target
                for other in selected
                if other is not record
                for target in other["covered"]
            }
            if self.covered_targets <= other_coverage:
                selected.remove(record)

        return [deepcopy(record["candidate"]) for record in selected]
