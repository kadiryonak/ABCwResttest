"""One complete test-generation run, reusable by the CLI and the benchmark.

Pipeline: load OpenAPI -> discover branches by calling each operation once ->
probe inferred dependencies -> search. Every executed candidate is recorded
in the archive, whatever the strategy.

Two search modes:

* ``archive`` (default, plan step C2): one search spends the whole budget on
  every uncovered target of every kind, see ``src/algorithms/``.
* ``per_target``: for each uncovered observed branch target in turn, one
  search maximises that target's fitness (the earlier design).
"""

import random
from dataclasses import dataclass, field

import requests

from .evaluation.archive import TestArchive
from .algorithms import ABC, ALGORITHMS, ALIASES, PerTargetRandomSearch, algorithm
from .sut.auth import authenticator_for
from .evaluation.budget import RequestBudgetExceeded
from .representation.candidates import mutate_candidate
from .sut.dependency_validation import probe_inferred_dependencies
from .minimization import minimize as minimize_suite_stage
from .sut.openapi_reader import load_operations
from .evaluation.execution import RequestCounter, execute_candidate, fitness_function, random_sampling
from .sampling import CHAIN_MODES, chain_strategy
from .representation.sequences import LEGACY_OPTIONS, SequenceOptions, crossover, infer_dependencies
from .evaluation.targets import (BRANCH, LINE, STATUS, documented_status_targets, line_targets,
                      sort_key)


# Per-target loop (``search="per_target"``): only these two.
PER_TARGET_STRATEGIES = {"abc": ABC, "random": PerTargetRandomSearch}
# Every name ``run_generation(strategy=...)`` accepts in archive mode.
STRATEGIES = sorted(ALGORITHMS) + sorted(ALIASES)
SEARCH_MODES = ("archive", "per_target")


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


def _execute(candidate, config, operations_by_source, archive, counter, auth):
    """Run a test, resetting first when any of its operations needs a reset."""
    reset = None
    if any(config.reset_path_for(operations_by_source[(action["method"], action["path"])])
           for action in candidate):
        reset = config.reset_path
    return execute_candidate(candidate, config.base_url, archive, reset, counter, auth)


def _operation_for(target, archive, operations):
    """The operation a test for ``target`` should end with.

    Branches and lines map to the operation that first reached them; a
    status target names its operation. Unknown (never reached): any operation.
    """
    source = None
    if target is not None and target.kind == BRANCH:
        source = archive.branch_sources.get(target.name)
    elif target is not None and target.kind == LINE:
        source = archive.line_sources.get(target.name)
    elif target is not None and target.kind == STATUS:
        method, _, path = target.name.partition(" ")
        source = (method, path)
    for operation in operations:
        if (operation["method"], operation["path"]) == source:
            return operation
    return random.choice(operations)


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
    # (target, best_fitness, search); one (None, None, search) in archive mode
    searches: list = field(default_factory=list)
    # Stage 2 (``minimize=True``): the minimized, re-verified final suite.
    suite: object = None

    @property
    def last_search(self):
        return self.searches[-1][2] if self.searches else None


def run_generation(config, *, strategy="abc", seed=42, http_budget=3000,
                   max_actions=4, population_size=None, limit=None,
                   max_iterations=10, probe_dependencies=True, log=print,
                   smart_sampling=0.5, negative_rate=0.1, free_structure=True,
                   search="archive", patience=None, search_options=None,
                   chain_mode="rebind", minimize=False, shrink_tests=True):
    """``smart_sampling``, ``negative_rate`` and ``free_structure`` are the
    ``SequenceOptions``; ``smart_sampling=1, negative_rate=0,
    free_structure=False`` reproduces the target-ending sampler exactly.
    ``search`` is ``"archive"`` or ``"per_target"``; ``max_iterations`` only
    applies to ``per_target`` (the archive search runs until the budget ends).

    ``minimize`` runs stage 2 after the search (``src/minimization.py``): set
    cover over the archive, test case minimization (``shrink_tests``) and a
    verification run. Its requests are counted separately
    (``result.suite.http_requests``), outside ``http_budget``."""
    if max_actions < 1:
        raise ValueError("max_actions must be positive")
    if search not in SEARCH_MODES:
        raise ValueError(f"search must be one of {SEARCH_MODES}")
    if chain_mode not in CHAIN_MODES:
        raise ValueError(f"chain_mode must be one of {CHAIN_MODES}")
    options = SequenceOptions(max_actions=max_actions, smart_sampling=smart_sampling,
                              negative_rate=negative_rate, free_structure=free_structure)
    if (options.smart_sampling, options.negative_rate, options.free_structure) == (
            LEGACY_OPTIONS.smart_sampling, LEGACY_OPTIONS.negative_rate,
            LEGACY_OPTIONS.free_structure):
        log("Sequence options: legacy (target-ending templates only)")
    else:
        log(f"Sequence options: {options}")
    # None: each algorithm uses the values of its own paper (ours: 40 and 5).
    if search == "per_target":
        population_size, limit = population_size or 40, limit or 5
        if strategy not in PER_TARGET_STRATEGIES:
            raise ValueError(f"per_target search supports {sorted(PER_TARGET_STRATEGIES)}")
        search_class = PER_TARGET_STRATEGIES[strategy]
    else:
        search_class = algorithm(strategy)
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
    chains = chain_strategy(chain_mode, operations_by_source, dependencies, options)
    log(f"Chain handling: {chain_mode}")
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
    if search == "archive":
        if not discovery_exhausted:
            log(f"\nArchive search ({search_class.name}) over every target kind")
            colony = search_class(
                archive,
                evaluate=lambda candidate: _execute(candidate, config, operations_by_source,
                                                    archive, http_counter, auth)[1],
                sample=lambda focus: chains.sample(_operation_for(focus, archive, operations)),
                mutate=chains.mutate,
                crossover=lambda first, second: crossover(first, second, operations_by_source,
                                                          max_actions),
                population_size=population_size, limit=limit, patience=patience,
                request_counter=http_counter, log=log, **(search_options or {}),
            ).run()
            result.searches.append((None, None, colony))
        _minimize(result, minimize, shrink_tests, config, operations_by_source, auth, log)
        return result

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
            return chains.sample(operation)

        def evaluate(candidate, branch_id=branch_id, outcome=outcome,
                     reset_path=reset_path):
            return fitness_function(candidate, base_url, branch_id, outcome,
                                    archive, reset_path, http_counter, auth)

        def mutate(candidate, peer, operation=operation, source=source):
            if options.free_structure or source in dependencies:
                return chains.mutate(candidate, peer)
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
    _minimize(result, minimize, shrink_tests, config, operations_by_source, auth, log)
    return result


def _minimize(result, minimize, shrink_tests, config, operations_by_source, auth, log):
    """Stage 2: optimize the final suite; requests counted outside the budget."""
    if not minimize:
        return
    counter = RequestCounter()
    if auth is not None:
        # Logins after a reset count here too, not against the spent search budget.
        auth.request_counter = counter

    def run(candidate):
        scratch = TestArchive()
        _execute(candidate, config, operations_by_source, scratch, counter, auth)
        return frozenset(scratch.covered_targets)

    log("\nTest suite optimization (stage 2)")
    result.suite = minimize_suite_stage(result.archive, run, operations_by_source,
                                        shrink_tests=shrink_tests, log=log,
                                        request_counter=counter)
