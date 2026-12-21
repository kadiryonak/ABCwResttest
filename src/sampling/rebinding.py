"""Chains that change freely and are re-bound after each change (our approach)."""

from ..representation.sequences import mutate_sequence, sample_candidate
from .base import ChainStrategy


class RebindingChains(ChainStrategy):
    """Sampling: a template chain ending at the operation (``smart_sampling``)
    or a free sequence whose inputs bind to earlier producers. Mutation: any
    value or structural operator; ``mutate_sequence`` shifts references,
    re-samples inputs whose producer was removed and binds new consumers."""

    mode = "rebind"

    def sample(self, operation):
        return sample_candidate(operation, self.operations_by_source,
                                self.dependencies, self.options)

    def mutate(self, candidate, peer):
        return mutate_sequence(candidate, peer, self.operations_by_source,
                               dependencies=self.dependencies,
                               max_actions=self.options.max_actions, options=self.options)
