"""Run prepared HTTP requests through FastAPI without opening a socket."""

import asyncio
from urllib.parse import unquote, urlsplit
from unittest.mock import patch

import requests

from examples.fastapi_demo.api import app


async def _direct_call(callable_, *args, **kwargs):
    # The installed AnyIO threadpool stalls in this restricted test environment.
    return callable_(*args, **kwargs)


def request_through_asgi(method, url, params=None, timeout=5, **kwargs):
    prepared = requests.Request(
        method=method, url=url, params=params, **kwargs
    ).prepare()
    address = urlsplit(prepared.url)
    body = prepared.body or b""
    if isinstance(body, str):
        body = body.encode()
    raw_path = address.path.encode()
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": method, "scheme": address.scheme,
        "path": unquote(address.path), "raw_path": raw_path,
        "query_string": address.query.encode(), "root_path": "",
        "headers": [(key.lower().encode(), value.encode())
                    for key, value in prepared.headers.items()],
        "client": ("test", 1234), "server": (address.hostname, address.port or 80),
    }

    async def run_app():
        first = True
        messages = []

        async def receive():
            nonlocal first
            if first:
                first = False
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.Event().wait()

        async def send(message):
            messages.append(message)

        with patch("fastapi.routing.run_in_threadpool", side_effect=_direct_call):
            await asyncio.wait_for(app(scope, receive, send), timeout)
        return messages

    messages = asyncio.run(run_app())
    start = next(message for message in messages if message["type"] == "http.response.start")
    response = requests.Response()
    response.status_code = start["status"]
    response.url = prepared.url
    response._content = b"".join(
        message.get("body", b"") for message in messages
        if message["type"] == "http.response.body"
    )
    response.headers = requests.structures.CaseInsensitiveDict(
        (key.decode(), value.decode()) for key, value in start["headers"]
    )
    return response
