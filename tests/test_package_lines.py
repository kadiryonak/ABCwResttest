import importlib
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from src.instrumentation import (get_line_catalog, get_line_scores, monitor_packages,
                                 monitored_modules, reset_branch_distances)


SERVICE = '''\
import functools

LIMIT = 3


def logged(function):
    @functools.wraps(function)
    def wrapper(*args):
        return function(*args)
    return wrapper


@logged
def check(value):
    """Docstrings own no bytecode."""
    if value > LIMIT:
        raise ValueError("too big")
    doubled = list(map(lambda item: item * 2, [value]))
    return doubled[0]


class Store:
    kind = "memory"

    def __init__(self):
        self.items = {}

    def get(self, key):
        def missing():
            return None
        return self.items[key] if key in self.items else missing()

    def size(
        self,
    ):
        return len(self.items)
'''


class PackageLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        root = Path(cls.directory.name)
        package = root / "shopdemo"
        package.mkdir()
        (package / "__init__.py").write_text("")
        (package / "service.py").write_text(SERVICE)
        sys.path.insert(0, str(root))
        cls.already = monitor_packages("shopdemo")
        cls.module = importlib.import_module("shopdemo.service")
        cls.lines = {line.strip(): number for number, line in
                     enumerate(SERVICE.splitlines(), start=1)}

    @classmethod
    def tearDownClass(cls):
        sys.path.remove(cls.directory.name)
        for name in [name for name in sys.modules if name.startswith("shopdemo")]:
            del sys.modules[name]
        cls.directory.cleanup()

    def line(self, text):
        return f"shopdemo/service.py:{self.lines[text]}"

    def test_catalog_contains_function_statements_only(self):
        catalog = set(monitored_modules()["shopdemo.service"])
        expected = {self.line(text) for text in (
            "def wrapper(*args):", "return function(*args)", "return wrapper",
            "if value > LIMIT:", 'raise ValueError("too big")',
            "doubled = list(map(lambda item: item * 2, [value]))", "return doubled[0]",
            "self.items = {}", "def missing():", "return None",
            "return self.items[key] if key in self.items else missing()",
            "return len(self.items)")}
        self.assertEqual(catalog, expected)
        self.assertEqual(self.already, [])

    def test_lines_are_scored_per_request(self):
        reset_branch_distances()
        self.assertEqual(self.module.check(2), 4)
        scores = get_line_scores()
        self.assertEqual(scores[self.line("if value > LIMIT:")], 1.0)
        self.assertEqual(scores[self.line("return doubled[0]")], 1.0)
        self.assertNotIn(self.line('raise ValueError("too big")'), scores)
        # The wrapper and check are separate units; both joined the catalog.
        self.assertIn(self.line("return function(*args)"), get_line_catalog())
        self.assertNotIn(self.line("self.items = {}"), get_line_catalog())

        reset_branch_distances()
        with self.assertRaises(ValueError):
            self.module.check(9)
        scores = get_line_scores()
        self.assertEqual(scores[self.line('raise ValueError("too big")')], 1.0)
        self.assertEqual(scores[self.line("return function(*args)")], 0.5)

    def test_methods_and_nested_functions(self):
        reset_branch_distances()
        store = self.module.Store()
        self.assertIsNone(store.get("x"))
        self.assertEqual(store.size(), 0)
        scores = get_line_scores()
        for text in ("self.items = {}", "def missing():", "return None",
                     "return self.items[key] if key in self.items else missing()",
                     "return len(self.items)"):
            self.assertEqual(scores[self.line(text)], 1.0, text)


if __name__ == "__main__":
    unittest.main()
