"""A second demo SUT without any web framework: a plain WSGI application.

It shows what a user of the generator has to provide for their own project:

1. ``@instrument_branches`` on the business functions to measure,
2. ``WSGITelemetryMiddleware`` around the WSGI app (telemetry goes into a
   response header, the JSON bodies stay the application's own),
3. a reset endpoint for test isolation,
4. an OpenAPI document (here a static file, because nothing generates one),
5. ``resttest.json`` that tells the generator how to start, reach and reset it.

Run: ``python app.py 8001``.
"""

import json
import re
import sys
from pathlib import Path
from wsgiref.simple_server import WSGIRequestHandler, make_server

# A real project would install the instrumentation package instead.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.instrumentation import WSGITelemetryMiddleware, instrument_branches  # noqa: E402


_items = {}


@instrument_branches
def add_item(quantity):
    if quantity >= 50:
        category = "bulk"
    else:
        category = "single"
    item_id = len(_items) + 1
    _items[item_id] = {"quantity": quantity, "category": category}
    return {"item_id": item_id, "category": category}


@instrument_branches
def reserve_item(item_id, amount):
    if item_id in _items:
        item = _items[item_id]
        if amount <= item["quantity"]:
            if item["category"] == "bulk":
                return {"reserved": True, "discount": True}
            return {"reserved": True, "discount": False}
        return {"reserved": False, "discount": False}
    return {"reserved": False, "discount": False}


def _json(start_response, status, body):
    data = json.dumps(body).encode()
    start_response(status, [("Content-Type", "application/json"),
                            ("Content-Length", str(len(data)))])
    return [data]


def _read_json(environ):
    length = int(environ.get("CONTENT_LENGTH") or 0)
    return json.loads(environ["wsgi.input"].read(length) or b"{}")


def _int_field(body, name):
    value = body.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
        raise ValueError(name)
    return value


RESERVATION = re.compile(r"^/items/(\d+)/reservations$")


def application(environ, start_response):
    method = environ["REQUEST_METHOD"]
    path = environ.get("PATH_INFO", "")
    try:
        if method == "GET" and path == "/__health":
            return _json(start_response, "200 OK", {"ok": True})
        if method == "POST" and path == "/__reset":
            _items.clear()
            return _json(start_response, "200 OK", {"reset": True})
        if method == "POST" and path == "/items":
            body = _read_json(environ)
            return _json(start_response, "201 Created",
                         add_item(_int_field(body, "quantity")))
        match = RESERVATION.match(path)
        if method == "POST" and match:
            body = _read_json(environ)
            return _json(start_response, "200 OK",
                         reserve_item(int(match.group(1)), _int_field(body, "amount")))
    except (ValueError, json.JSONDecodeError) as exc:
        return _json(start_response, "400 Bad Request", {"error": str(exc)})
    return _json(start_response, "404 Not Found", {"error": "not found"})


app = WSGITelemetryMiddleware(application)


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001
    with make_server("127.0.0.1", port, app, handler_class=_QuietHandler) as server:
        server.serve_forever()
