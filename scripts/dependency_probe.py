"""Run the controlled checkout dependency example against a live demo SUT."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.dependency_validation import compare_binding_group
from src.openapi_reader import load_operations
from src.sequences import infer_dependencies, response_reference


def main():
    base_url = os.environ.get("RESTTEST_BASE_URL", "http://127.0.0.1:8000")
    operations = load_operations(base_url)
    links = sorted(infer_dependencies(operations)[("POST", "/checkout")],
                   key=lambda link: link.input_path)
    prefix = [
        {"method": "GET", "path": "/catalog", "params": {}},
        {"method": "POST", "path": "/orders", "params": {},
         "json": {"product_id": response_reference(0, ("result", "product_id"))}},
    ]
    controls = [
        {"method": "POST", "path": "/checkout", "params": {},
         "json": {"order_id": value, "product_id": value}}
        for value in (0, 9)
    ]
    evidence = compare_binding_group(links, prefix, controls, base_url,
                                     reset_path="/__reset")
    print("Fields:", [link.input_path for link in links])
    for case in evidence.cases:
        print(f"trial={case.trial} bindings={case.bindings} "
              f"status={case.status} result={case.result} error={case.error}")
    print("Targets requiring all bindings in both trials:",
          sorted(evidence.exclusive_joint_targets))


if __name__ == "__main__":
    main()
