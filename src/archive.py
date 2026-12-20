"""Keep evaluated tests and the branches they cover."""

import json
from copy import deepcopy


class TestArchive:
    def __init__(self):
        self.evaluations = 0
        self._branch_ids = set()
        self.observed_branch_ids = set()
        self.branch_sources = {}
        self._tests = {}

    @property
    def targets(self):
        return {
            (branch_id, outcome)
            for branch_id in self._branch_ids
            for outcome in (False, True)
        }

    @property
    def covered_targets(self):
        return {
            target
            for record in self._tests.values()
            for target in record["covered"]
        }

    @property
    def uncovered_targets(self):
        return self.targets - self.covered_targets

    def record(self, candidate, branch_distances, branch_catalog=None,
               branch_sources=None):
        """Record every evaluation, merging repeated candidates."""
        self.evaluations += 1
        self._branch_ids.update(branch_distances)
        if branch_catalog is not None:
            self._branch_ids.update(branch_catalog)
            for branch_id in branch_catalog:
                source = (branch_sources or {}).get(
                    branch_id, (candidate[0]["method"], candidate[0]["path"])
                )
                self.branch_sources.setdefault(branch_id, source)
        self.observed_branch_ids.update(branch_distances)

        key = json.dumps(candidate, sort_keys=True)
        if key not in self._tests:
            self._tests[key] = {"candidate": deepcopy(candidate), "covered": set()}

        covered = self._tests[key]["covered"]
        for branch_id, distances in branch_distances.items():
            for outcome in (False, True):
                if distances["true" if outcome else "false"] == 0:
                    covered.add((branch_id, outcome))

    def compact_suite(self):
        """Greedily select tests covering all branches reached so far."""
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

        # Remove tests whose branches are covered by the other selected tests.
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
