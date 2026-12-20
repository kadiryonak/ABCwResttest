"""Compare a schema link against a standalone consumer execution."""

from copy import deepcopy
from dataclasses import dataclass
from itertools import product

import requests

from .candidates import random_sampling
from .sampler import execute_candidate
from .sequences import (Dependency, _get_input, _set_input, bind_sequence,
                        reset_path_for, response_reference, validate_sequence)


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


@dataclass(frozen=True)
class BindingCase:
    trial: int
    bindings: tuple[bool, ...]
    status: int | None
    covered: frozenset[tuple[str, bool]]
    result: object
    error: str | None = None


@dataclass(frozen=True)
class DependencyGroupEvidence:
    """Controlled observations; a single success is not a confidence score."""

    links: tuple[Dependency, ...]
    cases: tuple[BindingCase, ...]
    reset_path: str

    @property
    def exclusive_joint_targets(self):
        """Targets reached only when all bindings are enabled, in every trial."""
        per_trial = []
        for trial in sorted({case.trial for case in self.cases}):
            cases = [case for case in self.cases if case.trial == trial]
            if any(case.error for case in cases):
                return frozenset()
            joint = next(case for case in cases if all(case.bindings))
            partial = set().union(*(case.covered for case in cases
                                    if not all(case.bindings)))
            per_trial.append(set(joint.covered) - partial)
        return frozenset(set.intersection(*per_trial)) if per_trial else frozenset()


def compare_binding_group(links, producer_sequence, consumer_actions, base_url,
                          reset_path):
    """Repeat a full binding factorial with the same producer prefix per case.

    Each consumer action supplies literal control values for the tested fields.
    Reset before every case makes stateful executions comparable. A missing reset
    is rejected rather than treating unequal initial states as evidence.
    """
    links = tuple(links)
    consumer_actions = tuple(consumer_actions)
    if not links or not producer_sequence or not consumer_actions:
        raise ValueError("Links, producer sequence and consumer actions are required")
    if not reset_path:
        raise ValueError("A reset path is required for controlled comparisons")
    consumer_source = links[0].consumer
    if any(link.consumer != consumer_source for link in links):
        raise ValueError("All links must feed the same consumer")
    fields = [(link.input_location, link.input_path) for link in links]
    if len(fields) != len(set(fields)):
        raise ValueError("Each link must feed a different consumer field")
    producer_indices = []
    for link in links:
        indices = [index for index, action in enumerate(producer_sequence)
                   if (action["method"], action["path"]) == link.producer]
        if len(indices) != 1:
            raise ValueError("Each producer must occur exactly once in the prefix")
        producer_indices.append(indices[0])
    validate_sequence(producer_sequence)
    if any((action["method"], action["path"]) != consumer_source
           for action in consumer_actions):
        raise ValueError("Consumer action does not match the links")
    for action in consumer_actions:
        for link in links:
            try:
                value = _get_input(deepcopy(action), link)
            except (KeyError, TypeError) as exc:
                raise ValueError("Consumer control field is missing") from exc
            if isinstance(value, dict) and set(value) == {"$response"}:
                raise ValueError("Consumer controls must use literal values")

    cases = []
    for trial, consumer in enumerate(consumer_actions):
        for bindings in product((False, True), repeat=len(links)):
            candidate = deepcopy(producer_sequence)
            target = deepcopy(consumer)
            for enabled, link, index in zip(bindings, links, producer_indices):
                if enabled:
                    _set_input(target, link,
                               response_reference(index, link.response_path))
            candidate.append(target)
            validate_sequence(candidate)
            try:
                response, payload = execute_candidate(candidate, base_url,
                                                      reset_path=reset_path)
                cases.append(BindingCase(
                    trial=trial, bindings=bindings, status=response.status_code,
                    covered=_covered(payload["action_results"][-1]),
                    result=payload["result"],
                ))
            except (KeyError, IndexError, TypeError, ValueError,
                    requests.RequestException) as exc:
                cases.append(BindingCase(trial, bindings, None, frozenset(), None,
                                         f"{type(exc).__name__}: {exc}"))
    return DependencyGroupEvidence(links, tuple(cases), reset_path)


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
