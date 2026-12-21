"""Dominance-based population reduction of DABC-HS (Algorithms 4, 5 and 6).

The objectives are the uncovered targets: an individual's score on target
k is its h_k (higher is better; the paper minimizes the equivalent distance).

* ``dominates``: Algorithm 6 (DominanceComparator) on the uncovered targets.
* ``preference_sorting``: Algorithm 4. The best individual of each uncovered
  target goes to front F0; if F0 already exceeds the population size, all
  others form F1, otherwise they are ranked by fast non-dominated sorting.
* ``reduce_population``: Algorithm 5. Whole fronts are taken in rank order;
  the front that does not fit is cut by crowding distance.

Only targets on which the individuals differ are used as objectives: a
target where every individual has the same h (often 0) cannot change any
comparison, so dropping it gives the same result, faster.
"""


def objectives(individuals, targets):
    """Targets (sorted) on which the individuals' h values differ."""
    useful = []
    for target in targets:
        values = {individual.heuristics.get(target, 0.0) for individual in individuals}
        if len(values) > 1:
            useful.append(target)
    return sorted(useful, key=str)


def dominates(first, second, targets):
    """Algorithm 6: ``first`` is no worse on every target and better on one."""
    better = False
    for target in targets:
        a = first.heuristics.get(target, 0.0)
        b = second.heuristics.get(target, 0.0)
        if a < b:
            return False
        if a > b:
            better = True
    return better


def fast_non_dominated_sort(individuals, targets):
    """Deb's fast non-dominated sort; returns fronts as lists of indices."""
    count = len(individuals)
    dominated_by = [[] for _ in range(count)]    # i dominates these
    domination_count = [0] * count               # how many dominate i
    fronts = [[]]
    for i in range(count):
        for j in range(i + 1, count):
            if dominates(individuals[i], individuals[j], targets):
                dominated_by[i].append(j)
                domination_count[j] += 1
            elif dominates(individuals[j], individuals[i], targets):
                dominated_by[j].append(i)
                domination_count[i] += 1
    fronts[0] = [i for i in range(count) if domination_count[i] == 0]
    while fronts[-1]:
        following = []
        for i in fronts[-1]:
            for j in dominated_by[i]:
                domination_count[j] -= 1
                if domination_count[j] == 0:
                    following.append(j)
        fronts.append(following)
    return fronts[:-1]


def crowding_distance(individuals, front, targets):
    """Standard crowding distance of the individuals in ``front`` (indices)."""
    distance = {i: 0.0 for i in front}
    if len(front) <= 2:
        return {i: float("inf") for i in front}
    for target in targets:
        ordered = sorted(front, key=lambda i: individuals[i].heuristics.get(target, 0.0))
        low = individuals[ordered[0]].heuristics.get(target, 0.0)
        high = individuals[ordered[-1]].heuristics.get(target, 0.0)
        distance[ordered[0]] = distance[ordered[-1]] = float("inf")
        if high == low:
            continue
        for position in range(1, len(ordered) - 1):
            previous = individuals[ordered[position - 1]].heuristics.get(target, 0.0)
            following = individuals[ordered[position + 1]].heuristics.get(target, 0.0)
            distance[ordered[position]] += (following - previous) / (high - low)
    return distance


def preference_sorting(individuals, uncovered, size):
    """Algorithm 4: fronts (lists of indices) with the preferred tests in F0."""
    targets = objectives(individuals, uncovered)
    first = []
    for target in targets:
        best = max(range(len(individuals)), key=lambda i: (
            individuals[i].heuristics.get(target, 0.0), -len(individuals[i].candidate), -i))
        if best not in first:
            first.append(best)
    rest = [i for i in range(len(individuals)) if i not in first]
    if not rest:
        return [first], targets
    if len(first) > size:
        return [first, rest], targets
    subset = [individuals[i] for i in rest]
    fronts = [[rest[j] for j in front]
              for front in fast_non_dominated_sort(subset, targets)]
    return ([first] if first else []) + fronts, targets


def reduce_population(individuals, uncovered, size):
    """Algorithm 5: keep ``size`` individuals, by front then crowding distance."""
    if len(individuals) <= size:
        return list(individuals)
    fronts, targets = preference_sorting(individuals, uncovered, size)
    kept = []
    for front in fronts:
        if len(kept) + len(front) <= size:
            kept.extend(front)
            continue
        distance = crowding_distance(individuals, front, targets)
        ordered = sorted(front, key=lambda i: -distance[i])
        kept.extend(ordered[:size - len(kept)])
        break
    return [individuals[i] for i in kept]
