"""Compare search strategies on the same SUTs, HTTP budgets and seeds.

Each (SUT, strategy, seed) is run once with the largest budget. Coverage at a
smaller budget B is read from the coverage trace (last value with at most B
requests sent): the budget only decides when to stop, so this equals a separate
run with budget B (checked in tests/test_benchmark.py).

By default SUTs run in memory (FastAPI demo through ASGI, WSGI example through
WSGI) so that results are deterministic and fast; HTTP requests are still
counted exactly as on a network. ``--live`` starts each SUT from its config
and uses real TCP instead.

Usage:
  venv/bin/python scripts/benchmark.py --seeds 20 --budgets 500,1000,2000,3000
"""

import argparse
import contextlib
import csv
import importlib.util
import io
import math
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.generator import run_generation  # noqa: E402
from src.sut.sut_config import load_config, running_sut  # noqa: E402
from src.evaluation.targets import branch_target  # noqa: E402


SUTS = {
    "fastapi-demo": {"config": ROOT / "examples" / "fastapi_demo" / "resttest.json",
                     "hard_target": branch_target("create_shipment:eq:2", True)},
    "wsgi-inventory": {"config": ROOT / "examples" / "wsgi_inventory" / "resttest.json",
                       "hard_target": branch_target("reserve_item:eq:3", True)},
    # Needs --live and a running PostgreSQL (benchmark/fastapi-template/postgres.sh).
    "fastapi-template": {"config": ROOT / "benchmark" / "fastapi-template" / "resttest.json",
                         "hard_target": None, "live_only": True},
}

# Generation options per profile; a variant is "strategy" or "strategy:profile".
PROFILES = {
    "c2": {},  # run_generation defaults: one archive search, B1 options, rebinding chains
    "frozen": {"chain_mode": "frozen"},  # c2 with DABC-HS frozen chains
    "b1": {"search": "per_target"},
    "legacy": {"search": "per_target", "smart_sampling": 1.0, "negative_rate": 0.0,
               "free_structure": False},
}


def parse_variant(variant):
    strategy, _, profile = variant.partition(":")
    profile = profile or "c2"
    if profile not in PROFILES:
        raise SystemExit(f"Unknown profile {profile!r}; choose from {sorted(PROFILES)}")
    return strategy, profile


def _in_memory_sender(name):
    """Return (base_url, requests.request replacement) for an in-memory SUT."""
    if name == "fastapi-demo":
        from tests.asgi_client import request_through_asgi
        return "http://127.0.0.1:8000", request_through_asgi
    from tests.wsgi_client import make_wsgi_requester
    spec = importlib.util.spec_from_file_location(
        "wsgi_inventory_app", SUTS[name]["config"].parent / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return "http://wsgi.test", make_wsgi_requester(module.app)


def coverage_at(trace, budget):
    covered = 0
    for sent, count in trace:
        if sent > budget:
            break
        covered = count
    return covered


def requests_to_full_coverage(trace, total):
    return next((sent for sent, count in trace if count == total), None)


def run_one(name, variant, seed, budget, live, minimize=False):
    strategy, profile = parse_variant(variant)
    options = PROFILES[profile]
    if SUTS[name].get("live_only") and not live:
        raise SystemExit(f"{name} can only run with --live")
    config = load_config(SUTS[name]["config"], environ={})
    sink = io.StringIO()
    started = time.perf_counter()
    if live:
        with running_sut(config) as live_config, contextlib.redirect_stdout(sink):
            result = run_generation(live_config, strategy=strategy, seed=seed,
                                    http_budget=budget, log=lambda *_: None,
                                    minimize=minimize, **options)
    else:
        base_url, sender = _in_memory_sender(name)
        from dataclasses import replace
        config = replace(config, base_url=base_url)
        with patch("src.evaluation.execution.requests.request", side_effect=sender), \
                patch("src.sut.openapi_reader.requests.get",
                      side_effect=lambda url, timeout=5, **_: sender("GET", url, timeout=timeout)), \
                contextlib.redirect_stdout(sink):
            result = run_generation(config, strategy=strategy, seed=seed,
                                    http_budget=budget, log=lambda *_: None,
                                    minimize=minimize, **options)
    archive = result.archive
    greedy = archive.compact_suite()
    suite = result.suite
    return {
        "elapsed_s": time.perf_counter() - started,
        "total_targets": len(archive.targets),
        "trace": archive.trace,
        "first_covered": archive.first_covered,
        "evaluations": archive.evaluations,
        "http_sent": result.http_counter.sent,
        "greedy_tests": len(greedy),
        "greedy_requests": sum(map(len, greedy)),
        "suite": None if suite is None else {
            "tests": len(suite.tests), "requests": suite.requests,
            "set_cover_requests": suite.selected_requests,
            "optimal": int(suite.selection.optimal), "verified": int(suite.verified),
            "faults_kept": len(suite.faults_after & suite.faults_before),
            "faults": len(suite.faults_before), "stage_requests": suite.http_requests},
    }


def mann_whitney(x, y):
    """Two-sided Mann-Whitney U (normal approximation, tie-corrected) and A12."""
    combined = sorted((value, group) for group, values in ((0, x), (1, y))
                      for value in values)
    ranks = [0.0] * len(combined)
    index = 0
    ties = []
    while index < len(combined):
        end = index
        while end + 1 < len(combined) and combined[end + 1][0] == combined[index][0]:
            end += 1
        for position in range(index, end + 1):
            ranks[position] = (index + end) / 2 + 1
        ties.append(end - index + 1)
        index = end + 1
    n1, n2 = len(x), len(y)
    rank_x = sum(rank for rank, (_, group) in zip(ranks, combined) if group == 0)
    u1 = rank_x - n1 * (n1 + 1) / 2
    a12 = u1 / (n1 * n2)
    n = n1 + n2
    variance = n1 * n2 / 12 * ((n + 1) - sum(t ** 3 - t for t in ties) / (n * (n - 1)))
    if variance <= 0:
        return 1.0, a12
    z = (abs(u1 - n1 * n2 / 2) - 0.5) / math.sqrt(variance)
    return math.erfc(max(z, 0) / math.sqrt(2)), a12


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--budgets", default="500,1000,2000,3000")
    parser.add_argument("--strategies", default="abc,random",
                        help="variants: strategy or strategy:profile "
                             f"(profiles: {', '.join(PROFILES)}; default b1)")
    parser.add_argument("--baseline", default="random",
                        help="variant the others are compared with (MWU, A12)")
    parser.add_argument("--suts", default=",".join(SUTS))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--minimize", action="store_true",
                        help="run stage 2 (suite minimization) after the largest budget")
    parser.add_argument("--out", default=str(ROOT / "benchmark-results"))
    args = parser.parse_args()

    budgets = sorted(int(value) for value in args.budgets.split(","))
    strategies = args.strategies.split(",")
    suts = args.suts.split(",")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = []
    suites = []   # stage 2 results at the largest budget
    for name in suts:
        hard = SUTS[name]["hard_target"]
        for strategy in strategies:
            for seed in range(args.seeds):
                run = run_one(name, strategy, seed, budgets[-1], args.live, args.minimize)
                suites.append({"sut": name, "strategy": strategy, "seed": seed,
                               "greedy_tests": run["greedy_tests"],
                               "greedy_requests": run["greedy_requests"],
                               **(run["suite"] or {})})
                total = run["total_targets"]
                full = requests_to_full_coverage(run["trace"], total)
                hard_at = run["first_covered"].get(hard) if hard else None
                for budget in budgets:
                    rows.append({
                        "sut": name, "strategy": strategy, "seed": seed,
                        "budget": budget, "covered": coverage_at(run["trace"], budget),
                        "total_targets": total,
                        "full_coverage": int(full is not None and full <= budget),
                        "requests_to_full": full if full is not None and full <= budget else "",
                        "hard_target_covered": int(hard_at is not None and hard_at <= budget),
                        "requests_to_hard_target": hard_at if hard_at is not None and hard_at <= budget else "",
                    })
                print(f"{name:15s} {strategy:13s} seed={seed:2d} "
                      f"covered={coverage_at(run['trace'], budgets[-1])}/{total} "
                      f"full@{full} hard@{hard_at} {run['elapsed_s']:.1f}s", flush=True)

    csv_path = out_dir / f"runs-{stamp}.csv"
    with csv_path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    lines = [f"# Benchmark {stamp}", "",
             f"Seeds: {args.seeds} (0..{args.seeds - 1}); mode: {'live TCP' if args.live else 'in-memory'}; "
             f"strategies: {', '.join(strategies)}.", "",
             f"| SUT | Budget | Variant | Covered mean (sd) | Median | Full cov. runs | Hard target runs | p (MWU vs {args.baseline}) | Â12 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name in suts:
        for budget in budgets:
            groups = {strategy: [row for row in rows if row["sut"] == name
                                 and row["budget"] == budget and row["strategy"] == strategy]
                      for strategy in strategies}
            for strategy, group in groups.items():
                covered = [row["covered"] for row in group]
                total = group[0]["total_targets"]
                test = ""
                if strategy != args.baseline and args.baseline in groups:
                    p_value, a12 = mann_whitney(
                        covered, [row["covered"] for row in groups[args.baseline]])
                    test = f"{p_value:.4f} | {a12:.2f}"
                else:
                    test = "— | —"
                lines.append(
                    f"| {name} | {budget} | {strategy} | "
                    f"{statistics.mean(covered):.1f}/{total} ({statistics.pstdev(covered):.1f}) | "
                    f"{statistics.median(covered):g} | "
                    f"{sum(row['full_coverage'] for row in group)}/{len(group)} | "
                    f"{sum(row['hard_target_covered'] for row in group)}/{len(group)} | {test} |")
    if args.minimize:
        lines += ["", f"## Final test suite at {budgets[-1]} requests (stage 2)", "",
                  "| SUT | Variant | Greedy tests / requests | Set cover tests / requests "
                  "| After test case min. requests | Optimal | Verified | Faults kept "
                  "| Stage 2 requests |",
                  "|---|---|---|---|---|---|---|---|---|"]
        for name in suts:
            for strategy in strategies:
                group = [row for row in suites if row["sut"] == name
                         and row["strategy"] == strategy]
                mean = lambda key: statistics.mean(row[key] for row in group)
                lines.append(
                    f"| {name} | {strategy} | {mean('greedy_tests'):.1f} / "
                    f"{mean('greedy_requests'):.1f} | {mean('tests'):.1f} / "
                    f"{mean('set_cover_requests'):.1f} | {mean('requests'):.1f} | "
                    f"{sum(row['optimal'] for row in group)}/{len(group)} | "
                    f"{sum(row['verified'] for row in group)}/{len(group)} | "
                    f"{sum(row['faults_kept'] for row in group)}/"
                    f"{sum(row['faults'] for row in group)} | {mean('stage_requests'):.0f} |")
        suites_path = out_dir / f"suites-{stamp}.csv"
        with suites_path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(suites[0]))
            writer.writeheader()
            writer.writerows(suites)
    summary = "\n".join(lines) + "\n"
    summary_path = out_dir / f"summary-{stamp}.md"
    summary_path.write_text(summary)
    print()
    print(summary)
    print(f"Runs: {csv_path}\nSummary: {summary_path}")


if __name__ == "__main__":
    main()
