"""One complete test-generation run, reusable by the CLI and the benchmark.

Pipeline: load OpenAPI -> discover branches by calling each operation once ->
probe inferred dependencies -> for each uncovered observed target, run one
search (ABC or a baseline) that maximises the target's fitness. Every executed
candidate is recorded in the archive, whatever the strategy.
"""

import random
from dataclasses import dataclass, field

import requests

from .archive import TestArchive
from .auth import authenticator_for
from .baselines import RandomSearch
from .budget import RequestBudgetExceeded
from .candidates import mutate_candidate
from .dependency_validation import probe_inferred_dependencies
from .openapi_reader import load_operations
from .sampler import RequestCounter, execute_candidate, fitness_function, random_sampling
from .search import ABC
from .sequences import (LEGACY_OPTIONS, SequenceOptions, infer_dependencies,
                        mutate_sequence, sample_candidate)
from .targets import BRANCH, documented_status_targets, line_targets, sort_key


STRATEGIES = {"abc": ABC, "random": RandomSearch}


class TracingArchive(TestArchive):
    """Archive that remembers when (in HTTP requests) coverage changed."""

    def __init__(self, counter):
        super().__init__()
        self.counter = counter
        self.trace = []          # (http_requests_sent, covered_target_count)
        self.first_covered = {}  # target -> http_requests_sent when first covered

    def record(self, *args, **kwargs):
        result = super().record(*args, **kwargs)
        covered = self.covered_targets
        for target in covered:
            self.first_covered.setdefault(target, self.counter.sent)
        if not self.trace or self.trace[-1][1] != len(covered):
            self.trace.append((self.counter.sent, len(covered)))
        return result


def fetch_line_catalog(config, request_counter=None):
    """Every line id the SUT measures (one HTTP request)."""
    if request_counter is not None:
        request_counter.ensure(1)
        request_counter.record_attempt()
    response = requests.get(config.base_url + config.line_catalog_path, timeout=10)
    response.raise_for_status()
    return response.json()["lines"]


@dataclass
class GenerationResult:
    archive: TracingArchive
    http_counter: RequestCounter
    operations: list
    dependencies: dict
    dependency_reports: list
    searches: list = field(default_factory=list)  # (target, best_fitness, search)

    @property
    def last_search(self):
        return self.searches[-1][2] if self.searches else None


def run_generation(config, *, strategy="abc", seed=42, http_budget=3000,
                   max_actions=4, population_size=40, limit=5,
                   max_iterations=10, probe_dependencies=True, log=print,
                   smart_sampling=0.5, negative_rate=0.1, free_structure=True):
    """``smart_sampling``, ``negative_rate`` and ``free_structure`` are the
    ``SequenceOptions``; ``smart_sampling=1, negative_rate=0,
    free_structure=False`` reproduces the target-ending sampler exactly."""
    if max_actions < 1:
        raise ValueError("max_actions must be positive")
    options = SequenceOptions(max_actions=max_actions, smart_sampling=smart_sampling,
                              negative_rate=negative_rate, free_structure=free_structure)
    if (options.smart_sampling, options.negative_rate, options.free_structure) == (
            LEGACY_OPTIONS.smart_sampling, LEGACY_OPTIONS.negative_rate,
            LEGACY_OPTIONS.free_structure):
        log("Sequence options: legacy (target-ending templates only)")
    else:
        log(f"Sequence options: {options}")
    search_class = STRATEGIES[strategy]
    random.seed(seed)
    http_counter = RequestCounter(limit=http_budget)
    archive = TracingArchive(http_counter)
    base_url = config.base_url

    operations = load_operations(config, http_counter)
    auth = authenticator_for(config, http_counter)
    operations_by_source = {
        (operation["method"], operation["path"]): operation for operation in operations
    }
    dependencies = infer_dependencies(operations)
    archive.add_targets(documented_status_targets(operations))
    if config.line_catalog_path:
        archive.add_targets(line_targets(fetch_line_catalog(config, http_counter)))

    # Call every operation once so each branch is linked to its operation.
    discovery_exhausted = False
    for operation in operations:
        try:
            execute_candidate(random_sampling([operation]), base_url, archive,
                              config.reset_path_for(operation), http_counter, auth)
        except RequestBudgetExceeded:
            discovery_exhausted = True
            log("HTTP request budget exhausted during operation discovery.")
            break

    # Observe schema links without changing the search's random stream.
    dependency_reports = []
    if probe_dependencies and not discovery_exhausted:
        state = random.getstate()
        try:
            dependency_reports = probe_inferred_dependencies(
                operations_by_source, dependencies, base_url, http_counter,
                config=config, auth=auth,
            )
        finally:
            random.setstate(state)
    log("Dependency comparisons:")
    for report in dependency_reports:
        evidence = report.evidence
        log(f"{report.consumer}: producers={report.producer_sources}, "
            f"cases={len(evidence.cases) if evidence else 0}, "
            f"joint targets={sorted(evidence.exclusive_joint_targets) if evidence else []}, "
            f"HTTP requests={report.http_requests}, reason={report.reason}")

    result = GenerationResult(archive, http_counter, operations, dependencies,
                              dependency_reports)
    attempted = set()
    while not discovery_exhausted:
        # Only branch targets have a distance to search on (for now).
        remaining = {
            target for target in archive.uncovered_targets - attempted
            if target.kind == BRANCH and target.name in archive.observed_branch_ids
        }
        if not remaining:
            break
        target = min(remaining, key=sort_key)
        attempted.add(target)
        branch_id, outcome = target.name, target.outcome
        log(f"\nSearching for {target}")

        operation = operations_by_source[archive.branch_sources[branch_id]]
        source = (operation["method"], operation["path"])
        reset_path = config.reset_path_for(operation)

        def sample(operation=operation):
            return sample_candidate(operation, operations_by_source, dependencies, options)

        def evaluate(candidate, branch_id=branch_id, outcome=outcome,
                     reset_path=reset_path):
            return fitness_function(candidate, base_url, branch_id, outcome,
                                    archive, reset_path, http_counter, auth)

        def mutate(candidate, peer, operation=operation, source=source):
            if options.free_structure or source in dependencies:
                return mutate_sequence(candidate, peer, operations_by_source,
                                       dependencies=dependencies,
                                       max_actions=max_actions, options=options)
            return mutate_candidate(candidate, peer, operation,
                                    lower_bound=0, upper_bound=100)

        search = search_class(
            population_size=population_size, lower_bound=0, upper_bound=100,
            fitness_function=evaluate, sampling_function=sample,
            mutation_function=mutate, limit=limit,
        )
        best_candidate, best_fitness = search.run(
            max_iterations=max_iterations, target_fitness=1.0)
        result.searches.append((target, best_fitness, search))
        log(f"Target result: {best_candidate} {best_fitness}")
        if search.budget_exhausted:
            log("Stopping search at the HTTP request budget.")
            break
    return result
