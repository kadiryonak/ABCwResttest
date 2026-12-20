"""Line coverage of instrumented functions with ``sys.monitoring`` (PEP 669).

Each executable statement line of a registered function is a target. Within
one request a line gets the heuristic score used by EvoMaster and DABC-HS:

* ``1.0``: the line ran and completed at least once;
* ``0.5``: the line ran, but every run was interrupted by an exception;
* not reported (``0``): the line was not reached.

An exception "interrupts" a line when a ``RAISE`` event is reported for it, both
in the frame that raised and in every caller frame it passes through. A line
holding an explicit ``raise`` statement counts as completed, because raising is
what that statement is for.

``sys.monitoring`` exists from Python 3.12; on older versions nothing is
measured and the catalog stays empty.
"""

import ast
import sys
from contextvars import ContextVar


LINE_COMPLETED = 1.0
LINE_INTERRUPTED = 0.5

_monitoring = getattr(sys, "monitoring", None)
_tool_id = None

_line_ids = {}       # code object -> {line number: line id}
_raise_lines = {}    # code object -> line numbers holding a raise statement
_code_catalogs = {}  # code object -> every line id of the registered function

_line_runs = ContextVar("line_runs", default=None)        # line id -> [runs, interrupts]
_active_lines = ContextVar("active_lines", default=None)  # ordered line ids reached


def reset_line_coverage():
    _line_runs.set({})
    _active_lines.set({})


def get_line_catalog():
    """Line ids of the registered functions reached in this request."""
    return tuple((_active_lines.get() or {}).keys())


def get_line_scores():
    """Heuristic score of every line reached in this request."""
    return {
        line_id: LINE_COMPLETED if runs > interrupts else LINE_INTERRUPTED
        for line_id, (runs, interrupts) in (_line_runs.get() or {}).items()
    }


def statement_lines(definition):
    """Lines starting a statement, ``except`` clause or ``case`` in a body.

    ``definition`` is a function definition or a whole ``ast.Module``.
    """
    lines = set()
    raises = set()
    for statement in definition.body:
        for node in ast.walk(statement):
            if isinstance(node, (ast.stmt, ast.excepthandler)):
                lines.add(node.lineno)
            elif isinstance(node, ast.match_case):
                lines.add(node.pattern.lineno)
            if isinstance(node, ast.Raise):
                raises.add(node.lineno)
    return lines, raises


def _nested_code_objects(code):
    yield code
    for constant in code.co_consts:
        if isinstance(constant, type(code)):
            yield from _nested_code_objects(constant)


def register_unit(codes, lines, raise_lines, line_id, excluded=None):
    """Monitor ``lines`` in ``codes``, which together form one catalog unit.

    A unit is a function with the code nested in it (lambdas, inner
    functions, generator expressions). When any line of a unit runs, all its
    line ids join the request's catalog. ``line_id`` names a line number and
    ``excluded`` maps a code object to lines it must not report (its own
    ``def`` header, which never raises a LINE event). Only lines that really
    own bytecode are kept, so every registered line can be observed.

    Returns the unit's line ids in line order.
    """
    if _monitoring is None:
        return ()
    _ensure_tool()
    excluded = excluded or {}
    owned = {
        code: {line for _, _, line in code.co_lines() if line in lines}
        - excluded.get(code, set())
        for code in codes
    }
    kept = sorted(set().union(*owned.values())) if owned else []
    line_ids = {line: line_id(line) for line in kept}
    catalog = tuple(line_ids.values())
    for code, own in owned.items():
        if not own:
            continue
        _line_ids[code] = {line: line_ids[line] for line in own}
        _raise_lines[code] = set(raise_lines) & own
        _code_catalogs[code] = catalog
        _monitoring.set_local_events(_tool_id, code, _monitoring.events.LINE)
    return catalog


def register_function_lines(function_name, code, lines, raise_lines):
    """Monitor a decorated function's statement ``lines`` (ids ``name:line``)."""
    return register_unit(list(_nested_code_objects(code)), set(lines), raise_lines,
                         lambda line: f"{function_name}:{line}")


def _ensure_tool():
    global _tool_id
    if _tool_id is not None:
        return
    # Ids 0-2 and 5 are conventionally used by debuggers, coverage tools,
    # profilers and optimizers; prefer the free ones in between.
    for candidate in (3, 4, 0, 1, 2, 5):
        if _monitoring.get_tool(candidate) is None:
            _tool_id = candidate
            break
    else:
        raise RuntimeError("No free sys.monitoring tool id for line coverage")
    events = _monitoring.events
    _monitoring.use_tool_id(_tool_id, "resttest-lines")
    _monitoring.register_callback(_tool_id, events.LINE, _on_line)
    _monitoring.register_callback(_tool_id, events.RAISE, _on_raise)
    _monitoring.set_events(_tool_id, events.RAISE)


def _state():
    runs = _line_runs.get()
    if runs is None:
        reset_line_coverage()
        runs = _line_runs.get()
    return runs, _active_lines.get()


def _on_line(code, line_number):
    line_ids = _line_ids.get(code)
    if not line_ids:
        return _monitoring.DISABLE
    line_id = line_ids.get(line_number)
    if line_id is None:
        # Continuation lines of a statement are not targets; stop reporting them.
        return _monitoring.DISABLE
    runs, active = _state()
    if line_id not in runs:
        for catalog_id in _code_catalogs[code]:
            active.setdefault(catalog_id, None)
    runs.setdefault(line_id, [0, 0])[0] += 1
    return None


def _line_at(code, offset):
    for start, end, line in code.co_lines():
        if start <= offset < end:
            return line
    return None


def _on_raise(code, offset, exception):
    line_ids = _line_ids.get(code)
    if not line_ids:
        return
    line_number = _line_at(code, offset)
    if line_number in _raise_lines[code]:
        return
    line_id = line_ids.get(line_number)
    if line_id is None:
        return
    runs, _ = _state()
    if line_id in runs:
        runs[line_id][1] += 1
