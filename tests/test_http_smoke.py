"""Exercise the live HTTP smoke procedure through FastAPI's ASGI interface."""

import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from scripts import http_smoke
from tests.asgi_client import request_through_asgi


class HttpSmokeTests(unittest.TestCase):
    def test_smoke_procedure(self):
        with patch("scripts.http_smoke.requests.get", side_effect=lambda url, **kwargs:
                   request_through_asgi("GET", url, **kwargs)):
            with patch("scripts.http_smoke.requests.post", side_effect=lambda url, **kwargs:
                       request_through_asgi("POST", url, **kwargs)):
                with redirect_stdout(StringIO()):
                    http_smoke.main()


if __name__ == "__main__":
    unittest.main()
