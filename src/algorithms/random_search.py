"""Random search baselines.

* ``RandomSearch`` (``random``): fresh samples of any operation, no guidance.
  This is the RANDOM baseline of the literature (EvoMaster, DABC-HS).
* ``RandomFocusSearch`` (``random_focus``): fresh samples aimed at our focus
  target. It shares the focus selection with ``ArchiveABC``, so the
  difference between the two measures ABC's mutation and selection. (Called
  ``random`` in benchmarks 001-004.)
"""

import random

from .base import FocusedSearch, SearchAlgorithm


class RandomFocusSearch(FocusedSearch):
    """Fresh samples for the current focus; no mutation and no selection.

    It shares the focus selection with ``ArchiveABC``, so a difference between
    the two measures ABC's mutation and selection.
    """

    name = "random_focus"

    def _search(self):
        while True:
            self.iterations += 1
            for _ in range(self.population_size):
                self.change_focus_if_needed()
                self.evaluate(self.sample(self.focus), "random")
            self.report()


class RandomSearch(SearchAlgorithm):
    """Fresh samples of random operations until the budget ends."""

    name = "random"

    def _search(self):
        while True:
            self.iterations += 1
            for _ in range(self.population_size):
                self.evaluate(self.sample(None), "random")
            self.report()
