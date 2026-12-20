"""Record branch measurements while instrumented code executes."""

import operator
from contextlib import contextmanager
from contextvars import ContextVar

from .lines import reset_line_coverage


_branch_distances = ContextVar("branch_distances", default=None)
_active_branches = ContextVar("active_branches", default=None)


def reset_branch_distances():
    """Start a new request: clear branch and line measurements."""
    _branch_distances.set({})
    _active_branches.set({})
    reset_line_coverage()


def _register_instrumented_function(branch_ids, prerequisites):
    """Add an executed function's full branch catalog to this request."""
    active = _active_branches.get()
    if active is None:
        active = {}
        _active_branches.set(active)
    for branch_id in branch_ids:
        if branch_id in active and active[branch_id] != prerequisites[branch_id]:
            raise ValueError(f"Conflicting branch ID: {branch_id}")
        active[branch_id] = prerequisites[branch_id]


def get_branch_catalog():
    """Return branch IDs for instrumented functions reached in this request."""
    return tuple((_active_branches.get() or {}).keys())


def get_branch_prerequisites():
    return dict(_active_branches.get() or {})


def get_branch_distances():
    return {
        branch_id: dict(distances)
        for branch_id, distances in (_branch_distances.get() or {}).items()
    }


def _record_distances(branch_id, true_distance, false_distance):
    distances = _branch_distances.get()
    if distances is None:
        distances = {}
        _branch_distances.set(distances)
    previous = distances.get(branch_id, {})
    distances[branch_id] = {
        "true": min(true_distance, previous.get("true", true_distance)),
        "false": min(false_distance, previous.get("false", false_distance)),
    }


def _track_for_iterable(branch_id, iterable):
    """Record whether the iterable has at least one item or is empty."""
    iterator = iter(iterable)

    def tracked():
        try:
            first = next(iterator)
        except StopIteration:
            _record_distances(branch_id, 1, 0)
            return

        _record_distances(branch_id, 0, 1)
        yield first
        yield from iterator

    return tracked()


def _track_async_for_iterable(branch_id, iterable):
    """Record whether an async iterable has at least one item or is empty."""
    iterator = aiter(iterable)

    async def tracked():
        try:
            first = await anext(iterator)
        except StopAsyncIteration:
            _record_distances(branch_id, 1, 0)
            return

        _record_distances(branch_id, 0, 1)
        yield first
        async for item in iterator:
            yield item

    return tracked()


@contextmanager
def _track_while_loop(branch_id):
    """Record whether a while body executed, including exits via break."""
    entered = False

    def mark_entry():
        nonlocal entered
        entered = True

    try:
        yield mark_entry
    finally:
        if entered:
            _record_distances(branch_id, 0, 1)
        else:
            _record_distances(branch_id, 1, 0)


@contextmanager
def _track_selection(branch_ids):
    """Record which case, handler, or else block was entered."""
    selected = set()

    def mark(branch_id):
        selected.add(branch_id)

    try:
        yield mark
    finally:
        for branch_id in branch_ids:
            if branch_id in selected:
                _record_distances(branch_id, 0, 1)
            else:
                _record_distances(branch_id, 1, 0)


_OPERATORS = {
    "eq": operator.eq,
    "ne": operator.ne,
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
    "in": lambda left, right: operator.contains(right, left),
    "not_in": lambda left, right: not operator.contains(right, left),
    "is": operator.is_,
    "is_not": operator.is_not,
}


def _comparison_distances(operator_name, left, right):
    matched = _OPERATORS[operator_name](left, right)
    numeric = isinstance(left, (int, float)) and isinstance(right, (int, float))
    integer = isinstance(left, int) and isinstance(right, int)
    equality_distance = abs(left - right) if numeric else 1

    if operator_name == "eq":
        true_distance = 0 if matched else equality_distance
        false_distance = 1 if matched else 0
    elif operator_name == "ne":
        true_distance = 0 if matched else 1
        false_distance = equality_distance if matched else 0
    elif operator_name in ("in", "not_in", "is", "is_not"):
        true_distance = 0 if matched else 1
        false_distance = 1 if matched else 0
    elif integer:
        if operator_name == "lt":
            true_distance = max(0, left - right + 1)
            false_distance = max(0, right - left)
        elif operator_name == "le":
            true_distance = max(0, left - right)
            false_distance = max(0, right - left + 1)
        elif operator_name == "gt":
            true_distance = max(0, right - left + 1)
            false_distance = max(0, left - right)
        else:  # ge
            true_distance = max(0, right - left)
            false_distance = max(0, left - right + 1)
    else:
        true_distance = 0 if matched else 1
        false_distance = 1 if matched else 0

    return matched, true_distance, false_distance


def _record_comparison(branch_id, operator_name, left, right):
    matched, true_distance, false_distance = _comparison_distances(
        operator_name, left, right
    )

    _record_distances(branch_id, true_distance, false_distance)
    return matched


def _record_truthiness(branch_id, value):
    matched = bool(value)
    _record_distances(branch_id, 0 if matched else 1, 1 if matched else 0)
    return matched


def _record_not(branch_id, operand):
    return _record_truthiness(branch_id, not operand())


def _record_boolop(branch_id, operator_name, operands):
    if operator_name == "and":
        result = True
        for operand in operands:
            result = bool(operand())
            if not result:
                break
    else:
        result = False
        for operand in operands:
            result = bool(operand())
            if result:
                break
    _record_distances(branch_id, 0 if result else 1, 1 if result else 0)
    return result


def _record_chain(branch_id, link_ids, operator_names, operands):
    left = operands[0]()
    false_distances = []
    for link_id, operator_name, operand in zip(
        link_ids, operator_names, operands[1:]
    ):
        right = operand()
        matched, true_distance, false_distance = _comparison_distances(
            operator_name, left, right
        )
        _record_distances(link_id, true_distance, false_distance)
        if not matched:
            _record_distances(branch_id, true_distance, 0)
            return False
        false_distances.append(false_distance)
        left = right
    _record_distances(branch_id, 0, min(false_distances))
    return True


