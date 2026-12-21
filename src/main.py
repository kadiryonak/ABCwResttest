"""Command-line entry point: ``python -m src.main``.

Settings come from environment variables:
RESTTEST_CONFIG (SUT config file), RESTTEST_BASE_URL, RESTTEST_STRATEGY
(``abc`` or ``random``), RESTTEST_SEED, RESTTEST_MAX_ACTIONS, RESTTEST_HTTP_BUDGET,
RESTTEST_SMART_SAMPLING (0.5), RESTTEST_NEGATIVE_RATE (0.1) and
RESTTEST_FREE_STRUCTURE (1; 0 with SMART_SAMPLING=1 and NEGATIVE_RATE=0 is legacy)
and RESTTEST_SEARCH (``archive``: one search over every target, the default;
``per_target``: one search per branch target in turn) and RESTTEST_CHAIN_MODE
(``rebind``: chains change and are re-bound, the default; ``frozen``: smart
sampled chains only change values, as in DABC-HS) and RESTTEST_MINIMIZE
(1: after the search, minimize and re-verify the final suite, the default;
0: print the greedy ``compact_suite`` as before).
"""

import json
import os

from .generator import SEARCH_MODES, STRATEGIES, run_generation
from .sut.sut_config import load_config
from .evaluation.targets import TARGET_KINDS, sort_key


# SUT-specific settings (URL, OpenAPI source, reset) come from RESTTEST_CONFIG
# or the demo defaults; the search does not know which SUT it tests.
SUT_CONFIG = load_config()
BASE_URL = SUT_CONFIG.base_url
STRATEGY = os.environ.get("RESTTEST_STRATEGY", "abc")
SEED = int(os.environ.get("RESTTEST_SEED", "42"))
MAX_ACTIONS = int(os.environ.get("RESTTEST_MAX_ACTIONS", "4"))
HTTP_REQUEST_BUDGET = int(os.environ.get("RESTTEST_HTTP_BUDGET", "3000"))
SMART_SAMPLING = float(os.environ.get("RESTTEST_SMART_SAMPLING", "0.5"))
NEGATIVE_RATE = float(os.environ.get("RESTTEST_NEGATIVE_RATE", "0.1"))
FREE_STRUCTURE = os.environ.get("RESTTEST_FREE_STRUCTURE", "1") not in ("0", "false", "no")
SEARCH = os.environ.get("RESTTEST_SEARCH", "archive")
CHAIN_MODE = os.environ.get("RESTTEST_CHAIN_MODE", "rebind")
MINIMIZE = os.environ.get("RESTTEST_MINIMIZE", "1") not in ("0", "false", "no")
if MAX_ACTIONS < 1:
    raise ValueError("RESTTEST_MAX_ACTIONS must be positive")
if STRATEGY not in STRATEGIES:
    raise ValueError(f"RESTTEST_STRATEGY must be one of {sorted(STRATEGIES)}")
if SEARCH not in SEARCH_MODES:
    raise ValueError(f"RESTTEST_SEARCH must be one of {SEARCH_MODES}")

result = run_generation(SUT_CONFIG, strategy=STRATEGY, seed=SEED,
                        http_budget=HTTP_REQUEST_BUDGET, max_actions=MAX_ACTIONS,
                        smart_sampling=SMART_SAMPLING, negative_rate=NEGATIVE_RATE,
                        free_structure=FREE_STRUCTURE, search=SEARCH,
                        chain_mode=CHAIN_MODE, minimize=MINIMIZE)
archive = result.archive
http_counter = result.http_counter
operations = result.operations
dependency_reports = result.dependency_reports
abc = result.last_search

print("\nFinal Result:")
print("Strategy:", STRATEGY, "search:", SEARCH, "chains:", CHAIN_MODE, "seed:", SEED)
print("Evaluations:", archive.evaluations)
print("HTTP requests (including OpenAPI, resets and probes):", http_counter.sent)
print("HTTP request budget:", http_counter.limit)
print("Dependency probe HTTP requests:",
      sum(report.http_requests for report in dependency_reports))
for kind in TARGET_KINDS:
    known = archive.targets_of_kind(kind)
    if known:
        print(f"Covered {kind} targets:",
              f"{len(known & archive.covered_targets)}/{len(known)}")
print("Uncovered targets:", [
    str(target) for target in sorted(archive.uncovered_targets, key=sort_key)
])
print("Server errors (5xx, possible faults):", archive.server_errors or "none")
suite = result.suite
if suite is None:
    print("Test suite (greedy, not minimized):")
    print(json.dumps(archive.compact_suite(), indent=4))
else:
    print("Test suite optimization (outside the search budget):")
    print(f"  minimization archive: {suite.archive_tests} tests")
    print(f"  after set cover: {len(suite.tests)} tests, {suite.selected_requests} requests"
          f" ({'optimal' if suite.selection.optimal else 'best found'})")
    print(f"  after test case minimization: {len(suite.tests)} tests, "
          f"{suite.requests} requests")
    print(f"  verification: targets {len(suite.targets_after & suite.targets_before)}"
          f"/{len(suite.targets_before)}, faults "
          f"{len(suite.faults_after & suite.faults_before)}/{len(suite.faults_before)}, "
          f"{suite.seconds:.2f} s, {'passed' if suite.verified else 'LOST: ' + str(sorted(map(str, suite.lost)))}")
    print(f"  HTTP requests of this stage: {suite.http_requests}")
    print("Test suite:")
    print(json.dumps(suite.tests, indent=4))
