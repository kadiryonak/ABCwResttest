"""Common interface of the chain strategies."""

from ..representation.sequences import _visit_references


CHAIN_MODES = ("rebind", "frozen")


def has_references(candidate):
    """Does any request take an input from an earlier response?"""
    found = []
    for action in candidate:
        _visit_references(action, found.append)
        if found:
            return True
    return False


class ChainStrategy:
    """``sample(operation)`` makes a new candidate aimed at ``operation``;
    ``mutate(candidate, peer)`` makes a neighbour of ``candidate``."""

    mode = None

    def __init__(self, operations_by_source, dependencies, options):
        self.operations_by_source = operations_by_source
        self.dependencies = dependencies
        self.options = options

    def sample(self, operation):
        raise NotImplementedError

    def mutate(self, candidate, peer):
        raise NotImplementedError


def chain_strategy(mode, operations_by_source, dependencies, options):
    from .frozen import FrozenChains
    from .rebinding import RebindingChains
    strategies = {"rebind": RebindingChains, "frozen": FrozenChains}
    if mode not in strategies:
        raise ValueError(f"chain_mode must be one of {CHAIN_MODES}")
    return strategies[mode](operations_by_source, dependencies, options)
