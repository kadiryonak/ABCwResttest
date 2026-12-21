"""Second stage: optimize the final test suite after the search (plan D1).

Finding the best test for one target and finding the smallest suite that
covers all targets together are two different optimization problems. The
search (stage 1) maximizes coverage and faults; this module (stage 2) takes
the archive's coverage matrix and

1. **test suite minimization**: chooses the fewest tests that cover every
   covered target, then the fewest HTTP requests among those (set cover:
   ``min sum x_i  s.t.  sum_i a_ij x_i >= 1 for every target j``);
2. **test case minimization**: removes HTTP requests a chosen test does not
   need for the targets assigned to it;
3. **verification**: re-runs the final suite and compares the covered targets
   and the faults (5xx status targets) with the ones before.

Faults are operation-level 5xx targets, so keeping the targets keeps them.
"""

import time
from dataclasses import dataclass, field

from .representation.sequences import remove_action
from .evaluation.targets import SERVER_ERROR, STATUS


def faults(targets):
    """Unique faults: operations that answered 5xx."""
    return {target for target in targets
            if target.kind == STATUS and target.outcome == SERVER_ERROR}


# --- 1. Test suite minimization (set cover) --------------------------------

@dataclass
class SuiteSelection:
    indices: list          # chosen tests, as indices into the input list
    optimal: bool          # proven optimal (False: search limit reached)
    nodes: int             # branch-and-bound nodes explored


def minimize_suite(tests, targets=None, node_limit=1_000_000):
    """Choose tests covering ``targets`` (default: everything they cover).

    ``tests`` is a list of ``(candidate, covered_targets)``. The objective is
    lexicographic: fewest tests, then fewest HTTP requests (``len``). Exact
    branch and bound, seeded with a greedy solution; if ``node_limit`` is
    reached the best solution found so far is returned (``optimal=False``).
    """
    universe = set().union(*(set(covered) for _, covered in tests)) if tests else set()
    if targets is not None:
        universe &= set(targets)
    order = sorted(universe, key=str)
    bit = {target: 1 << position for position, target in enumerate(order)}
    full = (1 << len(order)) - 1
    if not full:
        return SuiteSelection([], True, 0)

    # Coverage as bit masks; keep the shortest test of each coverage set.
    best_of_mask = {}
    for index, (candidate, covered) in enumerate(tests):
        mask = 0
        for target in covered:
            mask |= bit.get(target, 0)
        if mask and (mask not in best_of_mask
                     or len(candidate) < len(tests[best_of_mask[mask]][0])):
            best_of_mask[mask] = index
    # Drop a test when another covers a superset with no more requests.
    items = sorted(((mask, len(tests[index][0]), index)
                    for mask, index in best_of_mask.items()),
                   key=lambda item: (-bin(item[0]).count("1"), item[1], item[2]))
    kept = []
    for mask, cost, index in items:
        if not any(mask & ~other == 0 and other_cost <= cost
                   for other, other_cost, _ in kept):
            kept.append((mask, cost, index))

    def score(chosen):
        return (len(chosen), sum(kept[i][1] for i in chosen))

    # Greedy start: most new targets, then fewest requests; then drop redundant.
    chosen, covered = [], 0
    while covered != full:
        position = max(range(len(kept)), key=lambda i: (
            bin(kept[i][0] & ~covered).count("1"), -kept[i][1]))
        chosen.append(position)
        covered |= kept[position][0]
    for position in sorted(chosen, key=lambda i: -kept[i][1]):
        rest = 0
        for other in chosen:
            if other != position:
                rest |= kept[other][0]
        if rest == full:
            chosen.remove(position)
    best = [list(chosen), score(chosen)]

    # For each target, the tests covering it (rarest target is branched on).
    covering = {b: [i for i, (mask, _, _) in enumerate(kept) if mask & b]
                for b in (1 << p for p in range(len(order)))}
    largest = max(bin(mask).count("1") for mask, _, _ in kept)
    cheapest = min(cost for _, cost, _ in kept)
    tests_of = {b: sum(1 << i for i in positions) for b, positions in covering.items()}
    min_cost = {b: min(kept[i][1] for i in positions) for b, positions in covering.items()}
    nodes = 0
    complete = True

    def search(chosen, covered, cost):
        nonlocal nodes, complete
        if nodes >= node_limit:
            complete = False
            return
        nodes += 1
        if covered == full:
            if (len(chosen), cost) < best[1]:
                best[0], best[1] = list(chosen), (len(chosen), cost)
            return
        missing = full & ~covered
        open_targets = sorted((b for b in covering if missing & b),
                              key=lambda b: len(covering[b]))
        # Lower bound: targets whose covering tests are pairwise disjoint each
        # need their own test (and at least that test's cheapest cost).
        used, disjoint, disjoint_cost = 0, 0, 0
        for b in open_targets:
            if not tests_of[b] & used:
                used |= tests_of[b]
                disjoint += 1
                disjoint_cost += min_cost[b]
        needed = max(disjoint, -(-bin(missing).count("1") // largest))
        bound = (len(chosen) + needed,
                 cost + disjoint_cost + (needed - disjoint) * cheapest)
        if bound >= best[1]:
            return
        target = open_targets[0]
        for position in sorted(covering[target], key=lambda i: (
                -bin(kept[i][0] & missing).count("1"), kept[i][1])):
            chosen.append(position)
            search(chosen, covered | kept[position][0], cost + kept[position][1])
            chosen.pop()

    # Essential tests: the only test covering some target is in every solution.
    forced, covered = [], 0
    for target_bit, positions in covering.items():
        if len(positions) == 1 and positions[0] not in forced:
            forced.append(positions[0])
            covered |= kept[positions[0]][0]
    search(forced, covered, sum(kept[i][1] for i in forced))
    return SuiteSelection([kept[i][2] for i in best[0]], complete, nodes)


# --- 2. Test case minimization ---------------------------------------------

def minimize_test(candidate, required, run, operations_by_source):
    """Drop requests while the test still covers every ``required`` target.

    ``run(candidate)`` executes a test and returns the targets it covered.
    Each request is tried once per pass (dependent fields are re-sampled by
    ``remove_action``); passes repeat until no request can be removed.
    Returns the smaller test and the targets its last accepted run covered.
    """
    current, covered = candidate, None
    changed = True
    while changed and len(current) > 1:
        changed = False
        for position in range(len(current) - 1, -1, -1):
            if position >= len(current) or len(current) < 2:
                continue
            try:
                shorter = remove_action(current, position, operations_by_source,
                                        allow_last=True)
            except ValueError:
                continue
            shorter_covered = run(shorter)
            if required <= shorter_covered:
                current, covered, changed = shorter, shorter_covered, True
    return current, covered


# --- 3. Whole stage --------------------------------------------------------

@dataclass
class MinimizedSuite:
    tests: list                              # final test suite
    targets_before: frozenset                # covered by the search archive
    targets_after: frozenset                 # covered when the suite is re-run
    archive_tests: int                       # tests in the minimization archive
    selected_requests: int                   # HTTP requests after set cover
    selection: SuiteSelection
    http_requests: int = 0                   # spent by this stage
    seconds: float = 0.0                     # wall time of the verification run
    lost: frozenset = field(default_factory=frozenset)

    @property
    def requests(self):
        return sum(len(test) for test in self.tests)

    @property
    def faults_before(self):
        return faults(self.targets_before)

    @property
    def faults_after(self):
        return faults(self.targets_after)

    @property
    def verified(self):
        return not self.lost


def minimize(archive, run, operations_by_source, shrink_tests=True,
             node_limit=1_000_000, log=print, request_counter=None):
    """Stage 2 on a finished search ``archive``; ``run`` executes one test."""
    start_requests = request_counter.sent if request_counter else 0
    before = frozenset(archive.covered_targets)
    matrix = archive.coverage_matrix()
    selection = minimize_suite(matrix, before, node_limit)
    tests = [matrix[index][0] for index in selection.indices]
    selected_requests = sum(len(test) for test in tests)
    log(f"Suite minimization: {len(matrix)} archived tests -> {len(tests)} tests, "
        f"{selected_requests} requests ({'optimal' if selection.optimal else 'best found'}, "
        f"{selection.nodes} nodes)")

    if shrink_tests:
        # Give each target to one test, so a test only keeps what it must.
        assigned = [set() for _ in tests]
        for target in before:
            owner = next((i for i, index in enumerate(selection.indices)
                          if target in matrix[index][1]), None)
            if owner is not None:
                assigned[owner].add(target)
        for i, test in enumerate(tests):
            if len(test) > 1:
                smaller, _ = minimize_test(test, assigned[i], run, operations_by_source)
                if len(smaller) < len(test):
                    log(f"Test case minimization: test {i + 1}: "
                        f"{len(test)} -> {len(smaller)} requests")
                tests[i] = smaller

    began = time.perf_counter()
    after = frozenset().union(*(run(test) for test in tests)) if tests else frozenset()
    seconds = time.perf_counter() - began
    result = MinimizedSuite(
        tests, before, after, len(matrix), selected_requests, selection,
        (request_counter.sent - start_requests) if request_counter else 0,
        seconds, frozenset(before - after))
    log(f"Final suite: {len(tests)} tests, {result.requests} requests; "
        f"targets {len(after & before)}/{len(before)}, faults "
        f"{len(result.faults_after & result.faults_before)}/{len(result.faults_before)}; "
        f"verification {'passed' if result.verified else 'LOST ' + str(sorted(map(str, result.lost)))}")
    return result
