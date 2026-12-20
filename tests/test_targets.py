import unittest

from src.archive import TestArchive
from src.targets import (BRANCH, LINE, STATUS, Target, branch_target, branch_targets,
                         covered_branch_targets, sort_key)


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


if __name__ == "__main__":
    unittest.main()
