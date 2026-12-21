import random
import re
import unittest
import uuid
from unittest.mock import patch

from src.sut.auth import AuthenticationError, TokenAuthenticator
from src.evaluation.budget import RequestBudgetExceeded, RequestCounter
from src.representation.candidates import mutate_candidate, random_sampling, sample_value
from src.sut.openapi_reader import parse_operations
from src.evaluation.execution import execute_candidate
from src.representation.sequences import infer_dependencies


DOCUMENT = {
    "security": [{"bearer": []}],
    "paths": {
        "/login": {"post": {
            "security": [],
            "requestBody": {"required": True, "content": {
                "application/x-www-form-urlencoded": {"schema": {
                    "type": "object", "required": ["username", "password"],
                    "properties": {
                        "username": {"type": "string"},
                        "password": {"type": "string"},
                        "grant_type": {"anyOf": [{"type": "string", "pattern": "^password$"},
                                                 {"type": "null"}]},
                    }}}}},
            "responses": {"200": {"description": "token"}},
        }},
        "/items": {"get": {"responses": {"200": {"description": "list"}}}},
        "/public": {"get": {"security": [{}, {"bearer": []}],
                            "responses": {"200": {"description": "ok"}}}},
    },
}


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.headers = {"x-resttest-telemetry": '{"branch_catalog": [], "branch_distances": {}}'}
        self._body = body if body is not None else {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


AUTH = {"login": {"path": "/login", "form": {"username": "admin", "password": "secret"}},
        "token_path": ["access_token"]}


class OpenApiFormAndSecurityTests(unittest.TestCase):
    def setUp(self):
        self.operations = {(op["method"], op["path"]): op
                           for op in parse_operations(DOCUMENT)}

    def test_form_body_and_security_are_read(self):
        login = self.operations[("POST", "/login")]
        self.assertEqual(login["request_body"]["media_type"], "form")
        self.assertFalse(login["secured"])                       # operation overrides
        self.assertTrue(self.operations[("GET", "/items")]["secured"])   # document level
        self.assertFalse(self.operations[("GET", "/public")]["secured"]) # {} = optional

    def test_sampling_puts_form_body_and_auth_flag_on_actions(self):
        random.seed(3)
        login = random_sampling([self.operations[("POST", "/login")]])[0]
        self.assertIn("form", login)
        self.assertNotIn("json", login)
        self.assertNotIn("auth", login)
        self.assertIn(login["form"].get("grant_type", "password"), ("password", None))
        items = random_sampling([self.operations[("GET", "/items")]])[0]
        self.assertIs(items["auth"], True)
        mutated = mutate_candidate([login], [login], self.operations[("POST", "/login")])[0]
        self.assertIn("form", mutated)

    def test_form_fields_can_consume_response_values(self):
        producer = {"method": "POST", "path": "/users", "parameters": [],
                    "response_schemas": {"200": {"type": "object", "properties": {
                        "username": {"type": "string"}}}}}
        links = infer_dependencies([producer, self.operations[("POST", "/login")]])
        self.assertEqual([(link.input_location, link.input_path)
                          for link in links[("POST", "/login")]],
                         [("form", ("username",))])


class FormatTests(unittest.TestCase):
    def test_formats_and_literal_patterns(self):
        random.seed(1)
        email = sample_value({"type": "string", "format": "email", "maxLength": 255})
        self.assertRegex(email, r"^[a-z0-9]+@example\.com$")
        self.assertEqual(uuid.UUID(sample_value({"type": "string", "format": "uuid"})).version, 4)
        self.assertRegex(sample_value({"type": "string", "format": "date-time"}),
                         r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertRegex(sample_value({"type": "string", "format": "date"}), r"^\d{4}-\d\d-\d\d$")
        self.assertEqual(sample_value({"type": "string", "pattern": "^password$"}), "password")
        mutated = mutate_candidate(
            [{"method": "GET", "path": "/u", "params": {"email": email}}],
            [{"method": "GET", "path": "/u", "params": {"email": email}}],
            {"parameters": [{"name": "email", "in": "query", "required": True,
                             "schema": {"type": "string", "format": "email"}}]})
        self.assertTrue(re.fullmatch(r"[a-z0-9]+@example\.com", mutated[0]["params"]["email"]))


class AuthenticationTests(unittest.TestCase):
    def send(self, **kwargs):
        self.sent.append(kwargs)
        if kwargs["url"].endswith("/login"):
            return FakeResponse(200, {"access_token": f"token-{len(self.sent)}"})
        return FakeResponse(200)

    def setUp(self):
        self.sent = []
        self.patches = [patch("src.evaluation.execution.requests.request", side_effect=self.send),
                        patch("src.sut.auth.requests.request", side_effect=self.send)]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in self.patches:
            item.stop()

    def test_logs_in_once_and_signs_only_secured_actions(self):
        counter = RequestCounter(limit=100)
        auth = TokenAuthenticator(AUTH, "http://sut", counter)
        candidate = [{"method": "GET", "path": "/public", "params": {}},
                     {"method": "GET", "path": "/items", "params": {}, "auth": True}]
        execute_candidate(candidate, "http://sut", reset_path="/__reset",
                          request_counter=counter, auth=auth)
        execute_candidate(candidate, "http://sut", reset_path="/__reset",
                          request_counter=counter, auth=auth)

        self.assertEqual(auth.logins, 1)
        self.assertEqual(counter.sent, 7)                       # 2 x (reset + 2) + login
        login = next(kw for kw in self.sent if kw["url"].endswith("/login"))
        self.assertEqual(login["data"], {"username": "admin", "password": "secret"})
        public, items = [kw for kw in self.sent if kw["url"].endswith(("/public", "/items"))][:2]
        self.assertNotIn("Authorization", public.get("headers") or {})
        self.assertEqual(items["headers"]["Authorization"], "Bearer token-3")

    def test_after_reset_refresh_logs_in_for_each_candidate(self):
        auth = TokenAuthenticator({**AUTH, "refresh": "after_reset"}, "http://sut")
        candidate = [{"method": "GET", "path": "/items", "params": {}, "auth": True}]
        for _ in range(3):
            execute_candidate(candidate, "http://sut", reset_path="/__reset", auth=auth)
        self.assertEqual(auth.logins, 3)

    def test_explicit_authorization_header_is_kept(self):
        auth = TokenAuthenticator(AUTH, "http://sut")
        candidate = [{"method": "GET", "path": "/items", "params": {}, "auth": True,
                      "headers": {"authorization": "Bearer forged"}}]
        execute_candidate(candidate, "http://sut", auth=auth)
        self.assertEqual(self.sent[-1]["headers"], {"authorization": "Bearer forged"})
        self.assertEqual(auth.logins, 0)

    def test_login_is_budgeted_before_the_candidate_starts(self):
        counter = RequestCounter(limit=2)
        auth = TokenAuthenticator(AUTH, "http://sut", counter)
        candidate = [{"method": "GET", "path": "/items", "params": {}, "auth": True}]
        with self.assertRaises(RequestBudgetExceeded):
            execute_candidate(candidate, "http://sut", reset_path="/__reset",
                              request_counter=counter, auth=auth)
        self.assertEqual(self.sent, [])

    def test_failed_login_is_reported(self):
        with patch("src.sut.auth.requests.request", return_value=FakeResponse(400)):
            with self.assertRaises(AuthenticationError):
                TokenAuthenticator(AUTH, "http://sut").headers()


if __name__ == "__main__":
    unittest.main()
