import unittest

from unittest.mock import patch

from src.evaluation.archive import TestArchive
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.evaluation.targets import (BRANCH, LINE, STATUS, Target, branch_target, branch_targets,
                         covered_branch_targets, documented_status_targets, sort_key,
                         status_class, status_target)


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code
        self.headers = {"x-resttest-telemetry": '{"branch_catalog": [], "branch_distances": {}}'}

    def json(self):
        return {"detail": "boom"} if self.status_code >= 500 else {"id": 1}


class TargetTests(unittest.TestCase):
    def test_branch_targets_have_two_sides(self):
        self.assertEqual(branch_targets(["f:eq:1"]),
                         {Target(BRANCH, "f:eq:1", False), Target(BRANCH, "f:eq:1", True)})

    def test_covered_branch_targets_use_zero_distance(self):
        distances = {"f:eq:1": {"true": 0, "false": 3}, "f:lt:2": {"true": 1, "false": 0}}
        self.assertEqual(covered_branch_targets(distances),
                         {branch_target("f:eq:1", True), branch_target("f:lt:2", False)})

    def test_sort_key_orders_mixed_kinds(self):
        targets = [Target(STATUS, "GET /a", "2xx"), Target(LINE, "f:3"),
                   branch_target("f:eq:1", True), branch_target("f:eq:1", False)]
        self.assertEqual([str(target) for target in sorted(targets, key=sort_key)],
                         ["f:eq:1=False", "f:eq:1=True", "line:f:3", "status:GET /a=2xx"])

    def test_archive_accepts_other_target_kinds(self):
        archive = TestArchive()
        line_3, line_4 = Target(LINE, "f:3"), Target(LINE, "f:4")
        ok = Target(STATUS, "GET /a", "2xx")
        candidate = [{"method": "GET", "path": "/a", "params": {}}]
        archive.record(candidate, {"f:eq:1": {"true": 0, "false": 2}}, ["f:eq:1"],
                       known_targets={line_3, line_4}, covered_targets={line_3, ok})

        self.assertEqual(archive.targets_of_kind(LINE), {line_3, line_4})
        self.assertEqual(archive.targets_of_kind(STATUS), {ok})
        self.assertEqual(archive.uncovered_targets,
                         {line_4, branch_target("f:eq:1", False)})
        self.assertEqual(archive.compact_suite(), [candidate])



class StatusTargetTests(unittest.TestCase):
    def test_status_class(self):
        self.assertEqual([status_class(code) for code in (200, 201, 302, "404", 503, "2XX")],
                         ["2xx", "2xx", "3xx", "4xx", "5xx", "2xx"])
        self.assertIsNone(status_class("default"))
        self.assertIsNone(status_class(101))

    def test_documented_statuses_become_known_targets(self):
        document = {"paths": {"/items/{id}": {"get": {
            "parameters": [{"name": "id", "in": "path", "schema": {"type": "integer"}}],
            "responses": {"200": {"description": "ok"}, "301": {"description": "moved"},
                          "404": {"description": "missing"}, "default": {"description": "x"}},
        }}}}
        self.assertEqual(documented_status_targets(parse_operations(document)), {
            Target(STATUS, "GET /items/{id}", "2xx"),
            Target(STATUS, "GET /items/{id}", "3xx"),
            Target(STATUS, "GET /items/{id}", "4xx"),
        })

    def test_observed_status_covers_its_class_and_reports_server_errors(self):
        archive = TestArchive()
        archive.add_targets({status_target("POST", "/items", 201)})
        candidate = [{"method": "POST", "path": "/items", "params": {}},
                     {"method": "GET", "path": "/items/{id}", "params": {},
                      "path_params": {"id": 1}}]
        with patch("src.evaluation.execution.requests.request",
                   side_effect=[FakeResponse(201), FakeResponse(503)]):
            _, payload = execute_candidate(candidate, "http://sut", archive)

        self.assertEqual(payload["action_statuses"], [201, 503])
        self.assertEqual(archive.uncovered_targets, set())
        self.assertEqual(archive.targets_of_kind(STATUS), {
            Target(STATUS, "POST /items", "2xx"), Target(STATUS, "GET /items/{id}", "5xx")})
        self.assertEqual(archive.server_errors, {"GET /items/{id}": [503]})
        self.assertEqual(archive.compact_suite(), [candidate])


if __name__ == "__main__":
    unittest.main()
