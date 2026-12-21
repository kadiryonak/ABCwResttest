"""Compare a schema link against a standalone consumer execution."""

from copy import deepcopy
from dataclasses import dataclass
from itertools import product
from math import ceil, floor

import requests

from ..representation.candidates import random_sampling
from ..evaluation.execution import RequestCounter, execute_candidate
from ..evaluation.targets import Target, covered_branch_targets
from ..representation.sequences import (Dependency, _get_input, _input_fields, _set_input, bind_sequence,
                        reset_path_for, response_reference, validate_sequence)


@dataclass(frozen=True)
class DependencyEvidence:
    link: Dependency
    bound_value: object
    standalone_status: int | None
    linked_status: int | None
    standalone_covered: frozenset[Target]
    linked_covered: frozenset[Target]
    gained_targets: frozenset[Target]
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
    covered: frozenset[Target]
    result: object
    error: str | None = None
    http_requests: int = 0


@dataclass(frozen=True)
class DependencyGroupEvidence:
    """Controlled observations; a single success is not a confidence score."""

    links: tuple[Dependency, ...]
    cases: tuple[BindingCase, ...]
    reset_path: str

    @property
    def http_requests(self):
        return sum(case.http_requests for case in self.cases)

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


@dataclass(frozen=True)
class DependencyProbeReport:
    consumer: tuple[str, str]
    producer_sources: tuple[tuple[str, str], ...]
    evidence: DependencyGroupEvidence | None
    reason: str | None = None

    @property
    def http_requests(self):
        return self.evidence.http_requests if self.evidence else 0


def _producer_prefix(links, operations_by_source, dependencies):
    """Build a topological prefix, including prerequisites of producers."""
    order = []
    visiting = set()
    visited = set()

    def visit(source):
        if source in visiting:
            raise ValueError("Cyclic producer dependencies")
        if source in visited:
            return
        visiting.add(source)
        for upstream in dependencies.get(source, []):
            visit(upstream.producer)
        visiting.remove(source)
        visited.add(source)
        order.append(source)

    for link in links:
        visit(link.producer)
    prefix = []
    positions = {}
    for source in order:
        action = random_sampling([operations_by_source[source]])[0]
        used_fields = set()
        for upstream in dependencies.get(source, []):
            field = (upstream.input_location, upstream.input_path)
            if upstream.producer in positions and field not in used_fields:
                _set_input(action, upstream,
                           response_reference(positions[upstream.producer],
                                              upstream.response_path))
                used_fields.add(field)
        positions[source] = len(prefix)
        prefix.append(action)
    validate_sequence(prefix)
    return prefix, tuple(order)


def _control_actions(links, operation, count):
    schemas = {(location, path): schema
               for location, path, schema in _input_fields(operation)}
    actions = []
    for trial in range(count):
        action = random_sampling([operation])[0]
        for link in links:
            schema = schemas[(link.input_location, link.input_path)]
            kind = schema.get("type")
            simple_numeric = not any(key in schema for key in (
                "const", "enum", "multipleOf", "exclusiveMinimum",
                "exclusiveMaximum", "oneOf", "anyOf", "allOf",
            ))
            if kind == "integer" and simple_numeric:
                low = ceil(schema.get("minimum", 0))
                high = floor(schema.get("maximum", 100))
                preferred = low if trial == 0 else min(high, low + 9)
                _set_input(action, link, preferred)
            elif kind == "number" and simple_numeric:
                low = schema.get("minimum", 0.0)
                high = schema.get("maximum", 100.0)
                _set_input(action, link,
                           float(low if trial == 0 else min(high, low + 9.0)))
            else:
                # The schema sampler handles constrained numbers and other types.
                if _get_input(action, link) is None:
                    raise ValueError("Missing sampled control field")
        actions.append(action)
    return actions


def probe_inferred_dependencies(operations_by_source, dependencies, base_url,
                                request_counter=None, trials=2,
                                max_bindings=4, config=None, auth=None):
    """Run controlled groups for every inferred consumer when a reset exists."""
    reports = []
    for consumer, links in sorted(dependencies.items()):
        links = tuple(links)
        reset_path = next((reset_path_for(operations_by_source[source], config)
                           for source in (consumer, *(link.producer for link in links))
                           if reset_path_for(operations_by_source[source], config)),
                          None)
        if not reset_path:
            reports.append(DependencyProbeReport(consumer, (), None,
                                                 "No configured reset path"))
            continue
        if len(links) > max_bindings:
            reports.append(DependencyProbeReport(consumer, (), None,
                                                 "Too many binding combinations"))
            continue
        try:
            prefix, sources = _producer_prefix(links, operations_by_source,
                                               dependencies)
            controls = _control_actions(links, operations_by_source[consumer],
                                        trials)
            required = (len(controls) * (2 ** len(links)) * (len(prefix) + 2)
                        + _login_allowance(auth, len(controls) * (2 ** len(links))))
            if (request_counter is not None
                    and request_counter.remaining is not None
                    and request_counter.remaining < required):
                reports.append(DependencyProbeReport(
                    consumer, sources, None, "Insufficient HTTP request budget"
                ))
                continue
            evidence = compare_binding_group(links, prefix, controls, base_url,
                                             reset_path, request_counter, auth)
            reports.append(DependencyProbeReport(consumer, sources, evidence))
        except (KeyError, TypeError, ValueError) as exc:
            reports.append(DependencyProbeReport(consumer, (), None,
                                                 f"{type(exc).__name__}: {exc}"))
    return reports


def _login_allowance(auth, cases):
    """Upper bound on login requests while running ``cases`` reset candidates."""
    if auth is None:
        return 0
    return cases if auth.refresh == "after_reset" else 1


def compare_binding_group(links, producer_sequence, consumer_actions, base_url,
                          reset_path, request_counter=None, auth=None):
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

    counter = request_counter if request_counter is not None else RequestCounter()
    cases_count = len(consumer_actions) * (2 ** len(links))
    counter.ensure(cases_count * (len(producer_sequence) + 2)
                   + _login_allowance(auth, cases_count))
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
            before = counter.sent
            try:
                response, payload = _complete(execute_candidate(
                    candidate, base_url, reset_path=reset_path,
                    request_counter=counter, auth=auth))
                cases.append(BindingCase(
                    trial=trial, bindings=bindings, status=response.status_code,
                    covered=_covered(payload["action_results"][-1]),
                    result=payload["result"], http_requests=counter.sent - before,
                ))
            except (KeyError, IndexError, TypeError, ValueError,
                    requests.RequestException) as exc:
                cases.append(BindingCase(trial, bindings, None, frozenset(), None,
                                         f"{type(exc).__name__}: {exc}",
                                         counter.sent - before))
    return DependencyGroupEvidence(links, tuple(cases), reset_path)


def _complete(execution):
    """A probe needs every action sent; a broken reference makes it inconclusive."""
    response, payload = execution
    if payload["stopped_at"] is not None:
        raise ValueError(f"Chain stopped at action {payload['stopped_at']}: "
                         f"{payload['stopped_reason']}")
    return response, payload


def _covered(result):
    """Only measure the consumer action, not the producer's own branches."""
    return frozenset(covered_branch_targets(result["branch_distances"]))


def compare_dependency(link, operations_by_source, base_url,
                       consumer_action=None, producer_action=None, config=None,
                       auth=None):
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
    reset_path = (reset_path_for(consumer_operation, config)
                  or reset_path_for(producer_operation, config))

    standalone_status = None
    linked_status = None
    bound_value = None
    standalone_covered = frozenset()
    linked_covered = frozenset()
    error = None
    try:
        standalone_response, standalone = execute_candidate(
            [consumer_action], base_url, reset_path=reset_path, auth=auth
        )
        standalone_status = standalone_response.status_code
        standalone_covered = _covered(standalone["action_results"][-1])
        linked_response, linked = _complete(execute_candidate(
            bind_sequence(link, producer_action, consumer_action),
            base_url, reset_path=reset_path, auth=auth,
        ))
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
