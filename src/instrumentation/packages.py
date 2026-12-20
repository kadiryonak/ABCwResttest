"""Measure line coverage of whole packages without decorating their code.

``monitor_packages("app")`` installs an import hook. When a module of the
package is imported, its code object is compiled as usual, every function code
object inside it is registered with ``sys.monitoring`` (see ``lines.py``) and
then the module runs. Functions created by that module use exactly those code
objects, so their lines are measured with no change to the source.

Call it before the package is imported (a SUT driver does this first).
Modules imported earlier are not measured; ``monitor_packages`` reports them.

Line ids are ``relative/path.py:line``, relative to ``root`` (by default the
directory containing the package). A catalog unit is one top-level function or
method with the code nested in it. Module and class bodies run at import time,
not during requests, so they are not targets.
"""

import ast
import inspect
import sys
from importlib.abc import MetaPathFinder
from importlib.machinery import PathFinder, SourceFileLoader
from pathlib import Path

from .lines import register_unit, statement_lines


_FUNCTION_FLAGS = inspect.CO_NEWLOCALS
_registered_modules = {}   # module name -> tuple of line ids


def _is_function(code):
    return bool(code.co_flags & _FUNCTION_FLAGS)


def _definition_headers(tree):
    """First line of each def (decorator or ``def``) -> lines of its header."""
    headers = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first = min([node.lineno, *(item.lineno for item in node.decorator_list)])
            headers[first] = set(range(first, node.body[0].lineno))
    return headers


def _units(module_code):
    """Group code objects: each top-level function or method with its nested code."""
    units = []

    def nested(code):
        found = [code]
        for constant in code.co_consts:
            if isinstance(constant, type(code)):
                found.extend(nested(constant))
        return found

    def visit(container):
        for constant in container.co_consts:
            if not isinstance(constant, type(container)):
                continue
            if constant.co_name == "__annotate__":
                continue  # PEP 649 annotation functions run at import/introspection
            if _is_function(constant):
                units.append(nested(constant))
            else:  # a class body: its methods are units of their own
                visit(constant)

    visit(module_code)
    return units


def register_module(code, path, label):
    """Register every function of a compiled module; return its line ids."""
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    lines, raise_lines = statement_lines(tree)
    headers = _definition_headers(tree)
    catalog = []
    for unit in _units(code):
        excluded = {each: headers.get(each.co_firstlineno, set()) for each in unit}
        catalog.extend(register_unit(unit, lines, raise_lines,
                                     lambda line: f"{label}:{line}", excluded))
    return tuple(catalog)


class _MonitoringLoader(SourceFileLoader):
    def __init__(self, fullname, path, root):
        super().__init__(fullname, path)
        self.root = root

    def exec_module(self, module):
        code = self.get_code(module.__name__)
        label = Path(self.path).resolve().relative_to(self.root).as_posix()
        _registered_modules[module.__name__] = register_module(code, self.path, label)
        exec(code, module.__dict__)


class _MonitoringFinder(MetaPathFinder):
    def __init__(self, packages, root):
        self.packages = tuple(packages)
        self.root = root

    def _wanted(self, fullname):
        return any(fullname == name or fullname.startswith(name + ".")
                   for name in self.packages)

    def find_spec(self, fullname, path, target=None):
        if not self._wanted(fullname):
            return None
        spec = PathFinder.find_spec(fullname, path, target)
        if spec is None or type(spec.loader) is not SourceFileLoader:
            return spec
        spec.loader = _MonitoringLoader(fullname, spec.loader.path, self.root)
        return spec


def monitor_packages(*packages, root=None):
    """Measure lines of ``packages`` imported from now on.

    Returns the names of matching modules that were already imported and are
    therefore not measured.
    """
    if not packages:
        raise ValueError("Name at least one package to monitor")
    if root is None:
        spec = PathFinder.find_spec(packages[0])
        if spec is None or spec.origin is None:
            raise ImportError(f"Cannot locate package {packages[0]!r}")
        root = Path(spec.origin).resolve().parent.parent
    finder = _MonitoringFinder(packages, Path(root).resolve())
    sys.meta_path.insert(0, finder)
    return sorted(name for name in sys.modules if finder._wanted(name))


def monitored_modules():
    """Module name -> line ids registered for it."""
    return dict(_registered_modules)
