"""Command-line entry point: ``python -m src.main``.

Settings come from environment variables:
RESTTEST_CONFIG (SUT config file), RESTTEST_BASE_URL, RESTTEST_STRATEGY
(``abc`` or ``random``), RESTTEST_SEED, RESTTEST_MAX_ACTIONS, RESTTEST_HTTP_BUDGET.
"""

import json
import os

from .generator import STRATEGIES, run_generation
from .sut_config import load_config


# SUT-specific settings (URL, OpenAPI source, reset) come from RESTTEST_CONFIG
# or the demo defaults; the search does not know which SUT it tests.
SUT_CONFIG = load_config()
BASE_URL = SUT_CONFIG.base_url
STRATEGY = os.environ.get("RESTTEST_STRATEGY", "abc")
SEED = int(os.environ.get("RESTTEST_SEED", "42"))
MAX_ACTIONS = int(os.environ.get("RESTTEST_MAX_ACTIONS", "4"))
HTTP_REQUEST_BUDGET = int(os.environ.get("RESTTEST_HTTP_BUDGET", "3000"))
if MAX_ACTIONS < 1:
    raise ValueError("RESTTEST_MAX_ACTIONS must be positive")
if STRATEGY not in STRATEGIES:
    raise ValueError(f"RESTTEST_STRATEGY must be one of {sorted(STRATEGIES)}")

result = run_generation(SUT_CONFIG, strategy=STRATEGY, seed=SEED,
                        http_budget=HTTP_REQUEST_BUDGET, max_actions=MAX_ACTIONS)
archive = result.archive
http_counter = result.http_counter
operations = result.operations
dependency_reports = result.dependency_reports
abc = result.last_search

print("\nFinal Result:")
print("Strategy:", STRATEGY, "seed:", SEED)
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
