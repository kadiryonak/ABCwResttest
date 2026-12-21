import unittest

from examples.fastapi_demo.api import calculate_endpoint
from src.evaluation.archive import TestArchive
from src.evaluation.targets import branch_target


def candidate_for(x):
    return [{"method": "GET", "path": "/calculate", "params": {"x": x}}]


class ArchiveTests(unittest.TestCase):
    def test_ten_tests_cover_all_fifty_two_branches(self):
        archive = TestArchive()
        for x in (50, 75, 91, 95, 31, 0, 15, 40, 41, 50, 64):
            response = calculate_endpoint(x)
            archive.record(
                candidate_for(x), response["branch_distances"],
                response["branch_catalog"],
            )

        self.assertEqual(archive.evaluations, 11)
        self.assertEqual(len(archive.targets), 52)
        self.assertEqual(len(archive.covered_targets), 52)
        self.assertEqual(archive.uncovered_targets, set())
        self.assertEqual(len(archive.compact_suite()), 10)
        self.assertEqual(
            {test[0]["params"]["x"] for test in archive.compact_suite()},
            {50, 75, 91, 95, 31, 0, 15, 40, 41, 64},
        )

    def test_archive_reports_missing_branches(self):
        archive = TestArchive()
        response = calculate_endpoint(3)
        archive.record(
            candidate_for(3), response["branch_distances"],
            response["branch_catalog"],
        )

        self.assertEqual(len(archive.targets), 52)
        self.assertEqual(len(archive.observed_branch_ids), 21)
        self.assertEqual(len(archive.covered_targets), 22)
        self.assertEqual(
            archive.uncovered_targets,
            {
                branch_target("calculate:eq:1", True),
                branch_target("calculate:eq:2", True),
                branch_target("calculate:gt:3", True),
                branch_target("calculate:eq:4", True),
                branch_target("calculate:eq:4", False),
                branch_target("calculate:for:5", False),
                branch_target("calculate:eq:6", True),
                branch_target("calculate:while:7", False),
                branch_target("calculate:eq:9", True),
                branch_target("calculate:and:10", True),
                branch_target("calculate:gt:11", True),
                branch_target("calculate:lt:12", True),
                branch_target("calculate:lt:12", False),
                branch_target("calculate:chain:13", True),
                branch_target("calculate:lt:14", True),
                branch_target("calculate:lt:15", True),
                branch_target("calculate:lt:15", False),
                branch_target("calculate:match_case:16", True),
                branch_target("calculate:match_case:17", True),
                branch_target("calculate:gt:18", True),
                branch_target("calculate:gt:18", False),
                branch_target("calculate:match_case:19", False),
                branch_target("calculate:eq:20", True),
                branch_target("calculate:eq:21", True),
                branch_target("calculate:except:22", True),
                branch_target("calculate:except:23", True),
                branch_target("calculate:try_else:24", False),
                branch_target("calculate_bonus:gt:1", True),
                branch_target("calculate_bonus:eq:2", True),
                branch_target("calculate_bonus:eq:2", False),
            },
        )
        self.assertEqual(archive.compact_suite(), [candidate_for(3)])


if __name__ == "__main__":
    unittest.main()
