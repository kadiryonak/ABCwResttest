"""Check the REST API using actual HTTP requests to a running server."""

import os

import requests


BASE_URL = os.environ.get("RESTTEST_BASE_URL", "http://127.0.0.1:8000")


def check_response(response, expected_status):
    if response.status_code != expected_status:
        raise AssertionError(
            f"{response.request.method} {response.url}: "
            f"expected {expected_status}, got {response.status_code}: {response.text[:300]}"
        )
    return response.json()


def main():
    schema = check_response(requests.get(BASE_URL + "/openapi.json", timeout=5), 200)
    assert "/resources/{resource_id}" in schema["paths"]

    check_response(requests.post(BASE_URL + "/__reset", timeout=5), 200)
    created = check_response(
        requests.post(BASE_URL + "/resources", json={"value": 7}, timeout=5), 200
    )
    resource_id = created["result"]["id"]
    assert created["branch_distances"]["create_resource:eq:1"]["true"] == 0

    found = check_response(
        requests.get(BASE_URL + f"/resources/{resource_id}", timeout=5), 200
    )
    assert found["result"] == {"found": True, "value": 7, "special": True}
    assert found["branch_distances"]["read_resource:eq:2"]["true"] == 0

    check_response(requests.post(BASE_URL + "/__reset", timeout=5), 200)
    missing = check_response(
        requests.get(BASE_URL + f"/resources/{resource_id}", timeout=5), 404
    )
    assert missing["branch_distances"]["read_resource:in:1"]["false"] == 0

    catalog = check_response(requests.get(BASE_URL + "/catalog", timeout=5), 200)
    product_id = catalog["result"]["product_id"]
    order = check_response(
        requests.post(BASE_URL + "/orders", json={"product_id": product_id}, timeout=5),
        200,
    )
    assert order["result"]["accepted"] is True
    assert order["branch_distances"]["create_order:eq:1"]["true"] == 0

    order_id = order["result"]["order_id"]
    read_back = check_response(
        requests.get(BASE_URL + f"/orders/{order_id}", timeout=5), 200
    )
    assert read_back["result"] == {"found": True, "product_id": product_id}
    assert read_back["branch_distances"]["read_order:in:1"]["true"] == 0

    checkout = check_response(
        requests.post(BASE_URL + "/checkout", json={
            "product_id": product_id, "order_id": order_id,
        }, timeout=5), 200,
    )
    assert checkout["result"] == {"matched": True, "receipt_id": 1}
    assert checkout["branch_distances"]["checkout_order:eq:2"]["true"] == 0

    shipment = check_response(
        requests.post(BASE_URL + "/shipments", json={
            "receipt_id": checkout["result"]["receipt_id"], "weight": 42,
        }, timeout=5), 200,
    )
    assert shipment["result"] == {"shipped": True, "order_id": order_id}
    assert shipment["branch_distances"]["create_shipment:eq:2"]["true"] == 0

    print("HTTP smoke passed: OpenAPI, resource POST→GET, catalog→order→checkout→shipment")


if __name__ == "__main__":
    main()
