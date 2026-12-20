import random
import json
import os

from .archive import TestArchive
from .candidates import mutate_candidate
from .dependency_validation import compare_dependency
from .openapi_reader import load_operations
from .sampler import execute_candidate, random_sampling, fitness_function
from .search import ABC
from .sequences import infer_dependencies, mutate_sequence, reset_path_for, sample_sequence


random.seed(42)

BASE_URL = os.environ.get("RESTTEST_BASE_URL", "http://127.0.0.1:8000")
archive = TestArchive()


# OpenAPI'den operasyonları öğren.
operations = load_operations(BASE_URL)


# Her operasyonu bir kez çağırarak dal kimliklerini operasyonla eşleştir.
operations_by_source = {
    (operation["method"], operation["path"]): operation for operation in operations
}
dependencies = infer_dependencies(operations)
for operation in operations:
    candidate = random_sampling([operation])
    execute_candidate(candidate, BASE_URL, archive, reset_path_for(operation))

# Observe schema links without changing the ABC random stream or archive budget.
probe_random_state = random.getstate()
dependency_evidence = []
try:
    for links in dependencies.values():
        for link in links:
            dependency_evidence.append(
                compare_dependency(link, operations_by_source, BASE_URL)
            )
finally:
    random.setstate(probe_random_state)

print("Dependency comparisons:")
for evidence in dependency_evidence:
    link = evidence.link
    print(f"{link.producer} {link.response_path} -> {link.consumer} "
          f"{link.input_location} {link.input_path}: "
          f"standalone={evidence.standalone_status}, "
          f"linked={evidence.linked_status}, "
          f"new consumer targets={sorted(evidence.gained_targets)}, "
          f"error={evidence.error}")

attempted_targets = set()
while True:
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
    reset_path = reset_path_for(operation)

    def sample():
        return sample_sequence(operation, operations_by_source, dependencies)

    # Her ABC çalışması yalnızca seçilen dala yaklaşır.
    def evaluate(candidate):
        return fitness_function(
            candidate, BASE_URL, branch_id, outcome, archive, reset_path
        )

    def mutate(candidate, peer):
        if (operation["method"], operation["path"]) in dependencies:
            return mutate_sequence(candidate, peer, operations_by_source,
                                   dependencies=dependencies)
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

print("\nFinal Result:")
print("Evaluations:", archive.evaluations)
print("Covered branches:", f"{len(archive.covered_targets)}/{len(archive.targets)}")
print("Uncovered branches:", sorted(
    f"{branch_id}={outcome}"
    for branch_id, outcome in archive.uncovered_targets
))
print("Test suite:")
print(json.dumps(archive.compact_suite(), indent=4))
