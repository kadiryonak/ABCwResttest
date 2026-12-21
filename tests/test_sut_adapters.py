"""SUT independence: telemetry middleware, configuration and a non-FastAPI SUT."""

import asyncio
import contextlib
import importlib.util
import io
import json
import os
import random
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from src.instrumentation import (
    TELEMETRY_HEADER, ASGITelemetryMiddleware, WSGITelemetryMiddleware,
    instrument_branches,
)
from src.sut.openapi_reader import load_operations
from src.evaluation.execution import execute_candidate, read_telemetry
from src.representation.sequences import infer_dependencies
from src.sut.sut_config import DEMO_CONFIG, SutConfig, load_config
from src.evaluation.targets import BRANCH, LINE, branch_target
from tests.wsgi_client import make_wsgi_requester


ROOT = Path(__file__).resolve().parents[1]
WSGI_EXAMPLE = ROOT / "examples" / "wsgi_inventory"


@instrument_branches
def classify(value):
    if value > 10:
        return "big"
    return "small"


def _load_wsgi_example():
    spec = importlib.util.spec_from_file_location(
        "wsgi_inventory_app", WSGI_EXAMPLE / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TelemetryMiddlewareTests(unittest.TestCase):
    def test_wsgi_middleware_adds_header_and_keeps_body(self):
        def application(environ, start_response):
            result = classify(int(environ["QUERY_STRING"]))
            start_response("200 OK", [("Content-Type", "application/json")])
            return [json.dumps({"kind": result}).encode()]

        send = make_wsgi_requester(WSGITelemetryMiddleware(application))
        response = send("GET", "http://sut.test/classify?7")
        body, telemetry = read_telemetry(response)

        self.assertEqual(body, {"kind": "small"})
        self.assertIn(TELEMETRY_HEADER, response.headers)
        self.assertEqual(telemetry["branch_catalog"], ["classify:gt:1"])
        self.assertEqual(telemetry["branch_distances"]["classify:gt:1"],
                         {"true": 4, "false": 0})

    def test_wsgi_middleware_isolates_consecutive_requests(self):
        def application(environ, start_response):
            if environ["QUERY_STRING"]:
                classify(int(environ["QUERY_STRING"]))
            start_response("200 OK", [("Content-Type", "application/json")])
            return [b"{}"]

        send = make_wsgi_requester(WSGITelemetryMiddleware(application))
        send("GET", "http://sut.test/?20")
        _, telemetry = read_telemetry(send("GET", "http://sut.test/"))
        self.assertEqual(telemetry["branch_distances"], {})
        self.assertEqual(telemetry["branch_catalog"], [])

    def test_asgi_middleware_sees_measurements_from_worker_threads(self):
        """Sync endpoints run in a copied context; the header must include them."""
        async def application(scope, receive, send):
            await receive()
            # asyncio.to_thread copies the context, like framework thread pools.
            result = await asyncio.to_thread(classify, 15)
            body = json.dumps({"kind": result}).encode()
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"application/json")]})
            await send({"type": "http.response.body", "body": body})

        messages = []

        async def run():
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                messages.append(message)

            await ASGITelemetryMiddleware(application)(
                {"type": "http", "method": "GET", "path": "/", "headers": []},
                receive, send)

        asyncio.run(run())
        headers = dict(messages[0]["headers"])
        telemetry = json.loads(headers[TELEMETRY_HEADER.encode()])
        self.assertEqual(telemetry["branch_distances"]["classify:gt:1"],
                         {"true": 0, "false": 5})
        self.assertEqual(json.loads(messages[1]["body"]), {"kind": "big"})


class SutConfigTests(unittest.TestCase):
    def test_demo_defaults_reset_only_stateful_operations(self):
        self.assertEqual(DEMO_CONFIG.reset_path_for({"path": "/orders/{order_id}"}),
                         "/__reset")
        self.assertIsNone(DEMO_CONFIG.reset_path_for({"path": "/calculate"}))

    def test_empty_scope_resets_every_operation_and_none_disables(self):
        everything = SutConfig(reset_scope=())
        self.assertEqual(everything.reset_path_for({"path": "/anything"}), "/__reset")
        self.assertIsNone(SutConfig(reset_path=None).reset_path_for({"path": "/orders"}))

    def test_json_file_resolves_relative_openapi_and_env_base_url(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "spec.json").write_text(json.dumps({"paths": {}}))
            config_path = Path(directory, "resttest.json")
            config_path.write_text(json.dumps({
                "base_url": "http://127.0.0.1:{port}", "openapi": "spec.json",
                "reset_path": None, "start_command": ["{python}", "app.py"],
            }))
            config = load_config(config_path, environ={
                "RESTTEST_BASE_URL": "http://override.test"})
        self.assertEqual(config.base_url, "http://override.test")
        self.assertEqual(config.openapi_location(),
                         ("file", str(Path(directory).resolve() / "spec.json")))
        self.assertEqual(config.start_command, ("{python}", "app.py"))

    def test_unknown_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory, "resttest.json")
            config_path.write_text(json.dumps({"base_ulr": "typo"}))
            with self.assertRaises(ValueError):
                load_config(config_path, environ={})

    def test_openapi_url_forms(self):
        config = SutConfig(base_url="http://sut.test")
        self.assertEqual(config.openapi_location(), ("url", "http://sut.test/openapi.json"))
        self.assertEqual(SutConfig(openapi="https://x.test/spec.json").openapi_location(),
                         ("url", "https://x.test/spec.json"))


class FrameworkIndependentSearchTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_wsgi_example()
        self.send = make_wsgi_requester(self.module.app)
        self.config = load_config(WSGI_EXAMPLE / "resttest.json", environ={
            "RESTTEST_BASE_URL": "http://wsgi.test"})

    def test_static_openapi_and_inferred_path_link(self):
        operations = load_operations(self.config)
        self.assertEqual({(op["method"], op["path"]) for op in operations},
                         {("POST", "/items"), ("POST", "/items/{item_id}/reservations")})
        links = infer_dependencies(operations)
        (link,) = links[("POST", "/items/{item_id}/reservations")]
        self.assertEqual((link.producer, link.response_path, link.input_location),
                         (("POST", "/items"), ("item_id",), "path"))

    def test_header_telemetry_drives_linked_execution(self):
        candidate = [
            {"method": "POST", "path": "/items", "params": {}, "json": {"quantity": 60}},
            {"method": "POST", "path": "/items/{item_id}/reservations", "params": {},
             "path_params": {"item_id": {"$response": {"action": 0, "path": ["item_id"]}}},
             "json": {"amount": 5}},
        ]
        with patch("src.evaluation.execution.requests.request", side_effect=self.send):
            _, payload = execute_candidate(candidate, self.config.base_url,
                                           reset_path="/__reset")
        self.assertEqual(payload["result"], {"reserved": True, "discount": True})
        self.assertEqual(payload["branch_distances"]["reserve_item:eq:3"]["true"], 0)
        self.assertEqual(payload["action_results"][0], {"item_id": 1, "category": "bulk"})

    def test_main_covers_wsgi_sut_from_config_alone(self):
        state = random.getstate()
        try:
            with patch.dict(os.environ, {"RESTTEST_CONFIG": str(WSGI_EXAMPLE / "resttest.json"),
                                         "RESTTEST_BASE_URL": "http://wsgi.test"}):
                with patch("src.evaluation.execution.requests.request", side_effect=self.send):
                    with patch("src.sut.openapi_reader.requests.get",
                               side_effect=AssertionError("OpenAPI must come from file")):
                        with contextlib.redirect_stdout(io.StringIO()):
                            run = runpy.run_module("src.main", run_name="__main__")
        finally:
            random.setstate(state)
        archive = run["archive"]
        self.assertEqual(archive.uncovered_targets, set())
        self.assertEqual(len(archive.targets_of_kind(BRANCH)), 8)
        self.assertEqual(len(archive.targets_of_kind(LINE)), 14)
        # The shortest test of the nested reservation branch is the bound chain.
        shortest = archive.best_test(branch_target("reserve_item:eq:3", True))
        self.assertEqual([action["path"] for action in shortest],
                         ["/items", "/items/{item_id}/reservations"])
        self.assertEqual(shortest[1]["path_params"]["item_id"],
                         {"$response": {"action": 0, "path": ["item_id"]}})


if __name__ == "__main__":
    unittest.main()
