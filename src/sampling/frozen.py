"""Frozen smart-sampled chains, as in DABC-HS (Sahin & Akay 2021, Sec. 5.2.3).

DABC-HS keeps a successful chain intact: "Mutations that change the
structure are not allowed. In addition, when two HTTP calls are chained to
each other, the change of path parameters is not allowed."
"""

import random

from ..representation.candidates import violate_action
from ..representation.sequences import (_chance, _visit_references, apply_negative_testing,
                         mutate_sequence, mutate_values, sample_free_sequence,
                         sample_sequence, validate_sequence)
from .base import ChainStrategy, has_references


NO_DEPENDENCIES = {}


def _references(action):
    found = []
    _visit_references(action, found.append)
    return found


class FrozenChains(ChainStrategy):
    """Sampling: with probability ``smart_sampling`` a template chain ending
    at the operation (smart sampling), otherwise independent random requests
    (random sampling, no bindings). Mutation: a chain only changes input
    values (bound fields are kept); an unbound test may also change its
    structure, without creating bindings."""

    mode = "frozen"

    def sample(self, operation):
        if _chance(self.options.smart_sampling):
            candidate = sample_sequence(operation, self.operations_by_source,
                                        self.dependencies,
                                        max_actions=self.options.max_actions)
        else:
            candidate = sample_free_sequence(self.operations_by_source, NO_DEPENDENCIES,
                                             self.options.max_actions)
        return apply_negative_testing(candidate, self.operations_by_source,
                                      self.options.negative_rate)

    def mutate(self, candidate, peer):
        if not has_references(candidate):
            return mutate_sequence(candidate, peer, self.operations_by_source,
                                   dependencies=NO_DEPENDENCIES,
                                   max_actions=self.options.max_actions,
                                   options=self.options)
        # Frozen chain: negative testing or a value mutation, nothing structural.
        if _chance(self.options.negative_rate):
            index = random.randrange(len(candidate))
            action = candidate[index]
            broken, description = violate_action(
                action, self.operations_by_source[(action["method"], action["path"])])
            # A violation may not drop a bound field (e.g. a missing body).
            if description is not None and _references(broken) == _references(action):
                result = list(candidate)
                result[index] = broken
                validate_sequence(result)
                return result
        return mutate_values(candidate, peer, self.operations_by_source, self.dependencies)
