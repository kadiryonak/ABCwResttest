import random
import json
import os

from .archive import TestArchive
from .budget import RequestBudgetExceeded
from .candidates import mutate_candidate
from .dependency_validation import probe_inferred_dependencies
from .openapi_reader import load_operations
from .sampler import RequestCounter, execute_candidate, random_sampling, fitness_function
from .search import ABC
from .sequences import infer_dependencies, mutate_sequence, sample_sequence
from .sut_config import load_config


random.seed(42)

# SUT-specific settings (URL, OpenAPI source, reset) come from RESTTEST_CONFIG
# or the demo defaults; the search below does not know which SUT it tests.
SUT_CONFIG = load_config()
BASE_URL = SUT_CONFIG.base_url
MAX_ACTIONS = int(os.environ.get("RESTTEST_MAX_ACTIONS", "4"))
HTTP_REQUEST_BUDGET = int(os.environ.get("RESTTEST_HTTP_BUDGET", "3000"))
if MAX_ACTIONS < 1:
    raise ValueError("RESTTEST_MAX_ACTIONS must be positive")
archive = TestArchive()
http_counter = RequestCounter(limit=HTTP_REQUEST_BUDGET)


# OpenAPI'den operasyonları öğren.
operations = load_operations(SUT_CONFIG, http_counter)


# Her operasyonu bir kez çağırarak dal kimliklerini operasyonla eşleştir.
operations_by_source = {
    (operation["method"], operation["path"]): operation for operation in operations
}
dependencies = infer_dependencies(operations)
discovery_exhausted = False
for operation in operations:
    candidate = random_sampling([operation])
    try:
        execute_candidate(candidate, BASE_URL, archive,
                          SUT_CONFIG.reset_path_for(operation), http_counter)
    except RequestBudgetExceeded:
        discovery_exhausted = True
        print("HTTP request budget exhausted during operation discovery.")
        break

# Observe schema links without changing the ABC random stream or archive budget.
probe_random_state = random.getstate()
try:
    dependency_reports = (
        probe_inferred_dependencies(
            operations_by_source, dependencies, BASE_URL, http_counter,
            config=SUT_CONFIG,
        ) if not discovery_exhausted else []
    )
finally:
    random.setstate(probe_random_state)

print("Dependency comparisons:")
for report in dependency_reports:
    print(f"{report.consumer}: producers={report.producer_sources}, "
          f"cases={len(report.evidence.cases) if report.evidence else 0}, "
          f"joint targets={sorted(report.evidence.exclusive_joint_targets) if report.evidence else []}, "
          f"HTTP requests={report.http_requests}, reason={report.reason}")

attempted_targets = set()
while not discovery_exhausted:
    remaining = {
        target
        for target in archive.uncovered_targets - attempted_targets
        if target[0] in archive.observed_branch_ids
    }
    if not remaining:
        break

    branch_id, outcome = sorted(remaining)[0]
    attempted_targets.add((branch_id, outcome))
    print(f"\nSearching for {branch_id}={outcome}")

    operation = operations_by_source[archive.branch_sources[branch_id]]
    reset_path = SUT_CONFIG.reset_path_for(operation)

    def sample():
        return sample_sequence(operation, operations_by_source, dependencies,
                               max_actions=MAX_ACTIONS)

    # Her ABC çalışması yalnızca seçilen dala yaklaşır.
    def evaluate(candidate):
        return fitness_function(
            candidate, BASE_URL, branch_id, outcome, archive, reset_path,
            http_counter
        )

    def mutate(candidate, peer):
        if (operation["method"], operation["path"]) in dependencies:
            return mutate_sequence(candidate, peer, operations_by_source,
                                   dependencies=dependencies,
                                   max_actions=MAX_ACTIONS)
        return mutate_candidate(candidate, peer, operation, lower_bound=0, upper_bound=100)

    abc = ABC(
        population_size=40,
        lower_bound=0,
        upper_bound=100,
        fitness_function=evaluate,
        sampling_function=sample,
        mutation_function=mutate,
        limit=5
    )
    best_candidate, best_fitness = abc.run(
        max_iterations=10, target_fitness=1.0
    )
    print("Target result:", best_candidate, best_fitness)
    if abc.budget_exhausted:
        print("Stopping search at the HTTP request budget.")
        break

print("\nFinal Result:")
print("Evaluations:", archive.evaluations)
print("HTTP requests (including OpenAPI, resets and probes):", http_counter.sent)
print("HTTP request budget:", http_counter.limit)
print("Dependency probe HTTP requests:",
      sum(report.http_requests for report in dependency_reports))
print("Covered branches:", f"{len(archive.covered_targets)}/{len(archive.targets)}")
print("Uncovered branches:", sorted(
    f"{branch_id}={outcome}"
    for branch_id, outcome in archive.uncovered_targets
))
print("Test suite:")
print(json.dumps(archive.compact_suite(), indent=4))
