"""Framework-independent ways for a SUT to expose branch telemetry.

A SUT normally should not change its JSON responses to be testable. These
adapters keep the response body untouched and send the measurements of one
request in a single HTTP response header instead:

* ``ASGITelemetryMiddleware`` wraps any ASGI application (FastAPI, Starlette,
  Litestar, Quart, Django ASGI, ...).
* ``WSGITelemetryMiddleware`` wraps any WSGI application (Flask, Django WSGI,
  Bottle, Falcon, a plain ``wsgiref`` app, ...).

Both reset the per-request state before the application runs, so endpoint code
must not call ``reset_branch_distances`` itself. Telemetry is complete only when
the response headers are sent after the handler finished; streaming responses
that send headers first are not supported.
"""

import json

from .lines import get_line_catalog, get_line_scores
from .runtime import (
    get_branch_catalog,
    get_branch_distances,
    get_branch_prerequisites,
    reset_branch_distances,
)


TELEMETRY_HEADER = "x-resttest-telemetry"


def telemetry_snapshot():
    """Return the measurements collected in the current request context."""
    return {
        "branch_catalog": list(get_branch_catalog()),
        "branch_prerequisites": {
            branch_id: [list(guard) for guard in guards]
            for branch_id, guards in get_branch_prerequisites().items()
        },
        "branch_distances": get_branch_distances(),
        "line_catalog": list(get_line_catalog()),
        "line_scores": get_line_scores(),
    }


def encode_telemetry():
    """Serialize the current request's telemetry as compact ASCII JSON."""
    return json.dumps(telemetry_snapshot(), separators=(",", ":"), ensure_ascii=True)


class ASGITelemetryMiddleware:
    """Add branch telemetry of each HTTP request as a response header."""

    def __init__(self, app, header=TELEMETRY_HEADER):
        self.app = app
        self.header = header.lower().encode("latin-1")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        # The new dictionaries live in this task's context. Thread pools used
        # for sync endpoints copy the context, so they record into the same
        # dictionaries and the header below sees their measurements.
        reset_branch_distances()

        async def send_with_telemetry(message):
            if message["type"] == "http.response.start":
                headers = [item for item in message.get("headers", [])
                           if item[0].lower() != self.header]
                headers.append((self.header, encode_telemetry().encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_telemetry)


class WSGITelemetryMiddleware:
    """Add branch telemetry of each request as a response header."""

    def __init__(self, app, header=TELEMETRY_HEADER):
        self.app = app
        self.header = header

    def __call__(self, environ, start_response):
        reset_branch_distances()

        def start_with_telemetry(status, headers, exc_info=None):
            headers = [item for item in headers if item[0].lower() != self.header]
            headers.append((self.header, encode_telemetry()))
            if exc_info is None:
                return start_response(status, headers)
            return start_response(status, headers, exc_info)

        return self.app(environ, start_with_telemetry)
