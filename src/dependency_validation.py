"""Compare a schema link against a standalone consumer execution."""

from dataclasses import dataclass

import requests

from .candidates import random_sampling
from .sampler import execute_candidate
from .sequences import Dependency, bind_sequence, reset_path_for


@dataclass(frozen=True)
class DependencyEvidence:
    link: Dependency
    bound_value: object
    standalone_status: int | None
    linked_status: int | None
    standalone_covered: frozenset[tuple[str, bool]]
    linked_covered: frozenset[tuple[str, bool]]
    gained_targets: frozenset[tuple[str, bool]]
    reset_path: str | None
    error: str | None = None

    @property
    def observed_effect(self):
        return self.error is None and bool(
            self.gained_targets or self.standalone_status != self.linked_status
        )


def _covered(result):
    """Only measure the consumer action, not the producer's own branches."""
    return frozenset(
        (branch_id, outcome)
        for branch_id, distances in result["branch_distances"].items()
        for outcome, key in ((True, "true"), (False, "false"))
        if distances[key] == 0
    )


def compare_dependency(link, operations_by_source, base_url,
                       consumer_action=None, producer_action=None):
    """Run standalone and linked candidates from the same configured reset.

    This is one observation. No effect does not disprove a dependency; without
    a reset endpoint the starting states are not guaranteed to be identical.
    """
    consumer_operation = operations_by_source[link.consumer]
    producer_operation = operations_by_source[link.producer]
    if consumer_action is None:
        consumer_action = random_sampling([consumer_operation])[0]
    if producer_action is None:
        producer_action = random_sampling([producer_operation])[0]
    reset_path = (reset_path_for(consumer_operation)
                  or reset_path_for(producer_operation))

    standalone_status = None
    linked_status = None
    bound_value = None
    standalone_covered = frozenset()
    linked_covered = frozenset()
    error = None
    try:
        standalone_response, standalone = execute_candidate(
            [consumer_action], base_url, reset_path=reset_path
        )
        standalone_status = standalone_response.status_code
        standalone_covered = _covered(standalone["action_results"][-1])
        linked_response, linked = execute_candidate(
            bind_sequence(link, producer_action, consumer_action),
            base_url, reset_path=reset_path,
        )
        linked_status = linked_response.status_code
        bound_value = linked["action_results"][0]
        for key in link.response_path:
            bound_value = bound_value[key]
        linked_covered = _covered(linked["action_results"][-1])
    except (KeyError, IndexError, TypeError, ValueError, requests.RequestException) as exc:
        error = f"{type(exc).__name__}: {exc}"
    return DependencyEvidence(
        link=link,
        bound_value=bound_value,
        standalone_status=standalone_status,
        linked_status=linked_status,
        standalone_covered=standalone_covered,
        linked_covered=linked_covered,
        gained_targets=(linked_covered - standalone_covered) if error is None else frozenset(),
        reset_path=reset_path,
        error=error,
    )
