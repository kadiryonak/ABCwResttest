"""Testing targets: what the search tries to cover.

A target is a ``(kind, name, outcome)`` triple:

* ``branch``: ``name`` is a branch id such as ``calculate:eq:1`` and
  ``outcome`` is ``True`` or ``False`` (each comparison has two sides).
* ``line``: ``name`` is ``function:line`` and ``outcome`` is ``None``.
* ``status``: ``name`` is ``"METHOD /path"`` and ``outcome`` is a status class
  such as ``"2xx"``.

Branch and line targets are measured; status targets are declared so that the
archive, the reports and the search can treat every kind the same way.
"""

from typing import NamedTuple


BRANCH = "branch"
LINE = "line"
STATUS = "status"
TARGET_KINDS = (BRANCH, LINE, STATUS)


class Target(NamedTuple):
    kind: str
    name: str
    outcome: object = None

    def __str__(self):
        if self.kind == BRANCH:
            return f"{self.name}={self.outcome}"
        if self.outcome is None:
            return f"{self.kind}:{self.name}"
        return f"{self.kind}:{self.name}={self.outcome}"


def branch_target(branch_id, outcome):
    return Target(BRANCH, branch_id, bool(outcome))


def branch_targets(branch_ids):
    """Both sides of every branch id."""
    return {
        branch_target(branch_id, outcome)
        for branch_id in branch_ids
        for outcome in (False, True)
    }


def covered_branch_targets(branch_distances):
    """Branch sides whose distance is zero in one measurement."""
    return {
        branch_target(branch_id, outcome)
        for branch_id, distances in branch_distances.items()
        for outcome, key in ((True, "true"), (False, "false"))
        if distances[key] == 0
    }


def line_target(line_id):
    return Target(LINE, line_id)


def line_targets(line_ids):
    return {line_target(line_id) for line_id in line_ids}


def covered_line_targets(line_scores):
    """Lines that completed (score 1); interrupted lines (0.5) stay uncovered."""
    return {line_target(line_id) for line_id, score in line_scores.items() if score >= 1}


def sort_key(target):
    """Deterministic order across kinds (outcomes may be bool, str or None)."""
    return (target.kind, target.name, repr(target.outcome))
