"""Heuristic value of every target for one executed test (plan step C1).

Each target gets ``h`` in [0, 1]: ``1`` means the test covers it, a value
between 0 and 1 means the test came close, ``0`` means no information. The
per-target archive keeps the best ``h`` of each target, so a search can tell
whether a new test made progress on any target, not only on the one it aims at.

* Branch: the branch distance of the target side, scaled into [0, 1]; when the
  branch sits inside other conditions and was not reached, the first enclosing
  guard that blocked it is scored instead (approach level, max 0.5).
* Line: 1 if the line completed, 0.5 if an exception interrupted it.
* Status class: 1 if the operation answered with that class, 0.5 if the
  operation was called but answered with another class.
"""

from .targets import STATUS, branch_target, line_target, operation_name, status_target


CALLED_OPERATION = 0.5


def _side(outcome):
    return "true" if outcome else "false"


def branch_heuristic(distances, prerequisites, branch_id, outcome):
    """``(h, distance, stage)`` of one branch side.

    ``distances`` and ``prerequisites`` are the measurements of one test.
    ``h`` is 1 exactly when the measured distance is 0.
    """
    guards = prerequisites.get(branch_id, [])
    if branch_id in distances:
        distance = distances[branch_id][_side(outcome)]
        h = 1 / (1 + distance)
        if guards:
            h = 0.5 + 0.5 * h
        return h, distance, "target"
    # Score the first enclosing guard that prevents reaching the target.
    for guard_id, guard_outcome in guards:
        if guard_id in distances and distances[guard_id][_side(guard_outcome)] > 0:
            distance = distances[guard_id][_side(guard_outcome)]
            return 0.5 / (1 + distance), distance, f"guard {guard_id}={guard_outcome}"
    # An earlier exception can skip a later condition without an enclosing
    # guard: no distance was measured for this test.
    return 0.0, None, "unreached"


def target_heuristics(candidate, payload, status_targets=()):
    """``{target: h}`` for every target the test gave information about.

    ``payload`` is the combined result of ``execute_candidate``.
    ``status_targets`` are the known status targets; each one whose operation
    was called gets at least ``CALLED_OPERATION``. Targets absent from the
    result have ``h = 0``.
    """
    distances = payload["branch_distances"]
    prerequisites = payload["branch_prerequisites"]
    values = {}
    for branch_id in set(distances) | set(prerequisites):
        for outcome in (False, True):
            h = branch_heuristic(distances, prerequisites, branch_id, outcome)[0]
            if h > 0:
                values[branch_target(branch_id, outcome)] = h
    for line_id, score in payload["line_scores"].items():
        if score > 0:
            values[line_target(line_id)] = min(score, 1.0)

    executed = candidate[:len(payload["action_statuses"])]
    called = {operation_name(action["method"], action["path"]) for action in executed}
    for target in status_targets:
        if target.kind == STATUS and target.name in called:
            values[target] = CALLED_OPERATION
    for action, code in zip(executed, payload["action_statuses"]):
        target = status_target(action["method"], action["path"], code)
        if target.outcome is not None:
            values[target] = 1.0
    return values

