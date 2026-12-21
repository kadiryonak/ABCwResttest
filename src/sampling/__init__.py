"""How candidates are sampled and mutated, and how request chains are kept.

A chain is a test whose later requests take inputs from earlier responses
(``{"$response": ...}`` references). Two strategies handle chains:

* ``RebindingChains`` (``chain_mode="rebind"``, default): chains are
  ordinary candidates. Structural mutations may insert, remove, replace or
  swap requests anywhere; references are shifted or re-bound so the chain
  stays valid, and a request that cannot be resolved stops the test.
* ``FrozenChains`` (``chain_mode="frozen"``, after DABC-HS, Sahin & Akay
  2021): a chain from smart sampling is frozen. Only input values change,
  bound fields never change and the structure never changes. Randomly
  sampled tests are independent requests: they are not bound to each other
  and their structural mutations create no bindings.

Both share the same sampling probabilities and negative testing
(``SequenceOptions``), so a comparison measures only the chain handling.
"""

from .base import CHAIN_MODES, ChainStrategy, chain_strategy, has_references
from .frozen import FrozenChains
from .rebinding import RebindingChains

__all__ = ["CHAIN_MODES", "ChainStrategy", "FrozenChains", "RebindingChains",
           "chain_strategy", "has_references"]
