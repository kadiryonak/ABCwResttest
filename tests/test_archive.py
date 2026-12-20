import unittest

from src.sut.api import calculate_endpoint
from src.archive import TestArchive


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
                ("calculate:eq:1", True),
                ("calculate:eq:2", True),
                ("calculate:gt:3", True),
                ("calculate:eq:4", True),
                ("calculate:eq:4", False),
                ("calculate:for:5", False),
                ("calculate:eq:6", True),
                ("calculate:while:7", False),
                ("calculate:eq:9", True),
                ("calculate:and:10", True),
                ("calculate:gt:11", True),
                ("calculate:lt:12", True),
                ("calculate:lt:12", False),
                ("calculate:chain:13", True),
                ("calculate:lt:14", True),
                ("calculate:lt:15", True),
                ("calculate:lt:15", False),
                ("calculate:match_case:16", True),
                ("calculate:match_case:17", True),
                ("calculate:gt:18", True),
                ("calculate:gt:18", False),
                ("calculate:match_case:19", False),
                ("calculate:eq:20", True),
                ("calculate:eq:21", True),
                ("calculate:except:22", True),
                ("calculate:except:23", True),
                ("calculate:try_else:24", False),
                ("calculate_bonus:gt:1", True),
                ("calculate_bonus:eq:2", True),
                ("calculate_bonus:eq:2", False),
            },
        )
        self.assertEqual(archive.compact_suite(), [candidate_for(3)])


if __name__ == "__main__":
    unittest.main()
