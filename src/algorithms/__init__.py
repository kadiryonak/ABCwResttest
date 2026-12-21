"""Search algorithms, all run under the same conditions (see ``base.py``).

=================  ==========================================================
``abc_archive``    Ours: one archive-guided ABC colony with a focus target
                   (C2, ``abc_archive.py``). ``abc`` is an alias.
``abc_classic``    Basic ABC for RESTful test suite generation (DABC-HS
                   paper, Algorithm 2): crossover + mutation, scalar fitness.
``dabc_hs``        DABC-HS (Sahin and Akay 2021, Algorithm 3).
``mio``            MIO (Arcuri 2018), the EvoMaster algorithm.
``random``         Random sampling, no guidance (literature baseline).
``random_focus``   Random sampling aimed at our focus target (ablation).
=================  ==========================================================

``per_target_abc`` and ``per_target_random`` are the older loop that runs one
search per branch target (``search="per_target"``).
"""

from .abc_archive import ArchiveABC
from .abc_classic import ClassicABC
from .mio import MIO
from .base import (AllTargetsCovered, FocusedSearch, FocusSelector, FoodSource, Individual,
                   SearchAlgorithm)
from .per_target_abc import ABC
from .per_target_random import RandomSearch as PerTargetRandomSearch
from .random_search import RandomFocusSearch, RandomSearch

ALGORITHMS = {
    "abc_archive": ArchiveABC,
    "abc_classic": ClassicABC,
    "mio": MIO,
    "random": RandomSearch,
    "random_focus": RandomFocusSearch,
}
ALIASES = {"abc": "abc_archive"}


def algorithm(name):
    """The search class registered as ``name`` (aliases allowed)."""
    name = ALIASES.get(name, name)
    if name not in ALGORITHMS:
        raise ValueError(f"Unknown algorithm {name!r}; choose from "
                         f"{sorted(ALGORITHMS) + sorted(ALIASES)}")
    return ALGORITHMS[name]
