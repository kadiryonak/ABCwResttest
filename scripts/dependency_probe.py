"""Probe every inferred dependency group against a live demo SUT."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.sut.dependency_validation import probe_inferred_dependencies
from src.sut.openapi_reader import load_operations
from src.evaluation.execution import RequestCounter
from src.representation.sequences import infer_dependencies


def main():
    base_url = os.environ.get("RESTTEST_BASE_URL", "http://127.0.0.1:8000")
    counter = RequestCounter()
    operations = load_operations(base_url, counter)
    by_source = {(operation["method"], operation["path"]): operation
                 for operation in operations}
    reports = probe_inferred_dependencies(by_source, infer_dependencies(operations),
                                          base_url, counter)
    for report in reports:
        print(f"Consumer: {report.consumer}, producers: {report.producer_sources}, "
              f"requests: {report.http_requests}, reason: {report.reason}")
        if report.evidence:
            print("Fields:", [link.input_path for link in report.evidence.links])
            for case in report.evidence.cases:
                print(f"trial={case.trial} bindings={case.bindings} "
                      f"status={case.status} result={case.result} "
                      f"requests={case.http_requests} error={case.error}")
            print("Targets requiring all bindings in both trials:",
                  sorted(report.evidence.exclusive_joint_targets))
    print("Total HTTP requests including OpenAPI:", counter.sent)


if __name__ == "__main__":
    main()
