"""Per-target heuristics and the per-target archive (plan step C1)."""

import unittest
from unittest.mock import patch

from examples.fastapi_demo.api import app
from src.evaluation.archive import TargetBest, TestArchive, improves
from src.evaluation.heuristics import CALLED_OPERATION, branch_heuristic, target_heuristics
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.representation.sequences import response_reference
from src.evaluation.targets import (STATUS, Target, branch_target, documented_status_targets,
                         line_target)
from tests.asgi_client import request_through_asgi


BASE_URL = "http://127.0.0.1:8000"


def _payload(distances=None, prerequisites=None, lines=None, statuses=()):
    return {"branch_distances": distances or {}, "branch_prerequisites": prerequisites or {},
            "line_scores": lines or {}, "action_statuses": list(statuses)}


class HeuristicTests(unittest.TestCase):
    def test_branch_heuristic_matches_distance_and_guards(self):
        distances = {"f:gt:1": {"true": 0, "false": 4}, "f:eq:2": {"true": 3, "false": 0}}
        guards = {"f:eq:2": [("f:gt:1", True)], "f:lt:3": [("f:gt:1", False)]}
        self.assertEqual(branch_heuristic(distances, guards, "f:gt:1", True), (1.0, 0, "target"))
        self.assertEqual(branch_heuristic(distances, guards, "f:gt:1", False)[0], 0.2)
        # Reached nested branch: 0.5 + 0.5 / (1 + 3).
        self.assertEqual(branch_heuristic(distances, guards, "f:eq:2", True)[0], 0.625)
        # Not reached: the blocking guard scores (0.5 / (1 + 4)).
        self.assertEqual(branch_heuristic(distances, guards, "f:lt:3", True),
                         (0.1, 4, "guard f:gt:1=False"))
        self.assertEqual(branch_heuristic(distances, {}, "f:xx:9", True)[0], 0.0)

    def test_target_heuristics_cover_every_kind(self):
        candidate = [{"method": "GET", "path": "/a"}, {"method": "POST", "path": "/b"}]
        status_targets = {Target(STATUS, "GET /a", "4xx"), Target(STATUS, "POST /b", "2xx"),
                          Target(STATUS, "GET /c", "2xx")}
        values = target_heuristics(candidate, _payload(
            distances={"f:gt:1": {"true": 0, "false": 1}},
            lines={"f:3": 1, "f:4": 0.5}, statuses=[200]), status_targets)
        self.assertEqual(values, {
            branch_target("f:gt:1", True): 1.0, branch_target("f:gt:1", False): 0.5,
            line_target("f:3"): 1.0, line_target("f:4"): 0.5,
            Target(STATUS, "GET /a", "2xx"): 1.0,
            Target(STATUS, "GET /a", "4xx"): CALLED_OPERATION,
            # POST /b was never sent (the chain stopped after the first action).
        })


class TargetArchiveTests(unittest.TestCase):
    def test_higher_value_wins_and_shorter_test_breaks_ties(self):
        self.assertTrue(improves(0.3, 3, None))
        self.assertFalse(improves(0.0, 1, None))
        best = TargetBest(0.5, 3, "k")
        self.assertTrue(improves(0.6, 4, best))
        self.assertTrue(improves(0.5, 2, best))
        self.assertFalse(improves(0.5, 3, best))
        self.assertFalse(improves(0.4, 1, best))

    def test_archive_keeps_shortest_covering_test(self):
        archive = TestArchive()
        target = branch_target("f:gt:1", True)
        long_test = [{"method": "GET", "path": "/a", "params": {}}] * 3
        short_test = [{"method": "GET", "path": "/a", "params": {"x": 1}}]
        self.assertEqual(archive.record(long_test, {}, heuristics={target: 0.4}), {target})
        self.assertEqual(archive.record(long_test[:2], {}, heuristics={target: 0.3}), set())
        self.assertEqual(archive.heuristic(target), 0.4)
        archive.record(long_test, {"f:gt:1": {"true": 0, "false": 2}},
                       heuristics={target: 1.0})
        self.assertEqual(archive.record(short_test, {"f:gt:1": {"true": 0, "false": 2}},
                                        heuristics={target: 1.0}), {target})
        self.assertEqual(archive.shortest_tests(), {target: short_test})
        self.assertEqual(archive.heuristic(branch_target("f:gt:1", False)), 0.0)

    def test_executed_chain_feeds_the_archive(self):
        operations = parse_operations(app.openapi())
        archive = TestArchive()
        archive.add_targets(documented_status_targets(operations))
        chain = [
            {"method": "GET", "path": "/calculate", "params": {"x": 5}},
            {"method": "GET", "path": "/catalog", "params": {}},
            {"method": "POST", "path": "/orders", "params": {},
             "json": {"product_id": response_reference(1, ("result", "product_id"))}},
        ]
        with patch("src.evaluation.execution.requests.request", side_effect=request_through_asgi):
            _, payload = execute_candidate(chain, BASE_URL, archive, reset_path="/__reset")
        self.assertEqual(payload["improved"], set(payload["heuristics"]))
        covered = {target for target, h in payload["heuristics"].items() if h == 1}
        self.assertEqual(covered, archive.covered_targets)
        self.assertEqual(archive.heuristic(Target(STATUS, "POST /orders", "4xx")),
                         CALLED_OPERATION)
        # Only the endpoints built on _response() report lines in the demo.
        self.assertTrue(archive.line_sources)
        self.assertEqual(set(archive.line_sources.values()), {("GET", "/calculate")})


if __name__ == "__main__":
    unittest.main()
