"""Run prepared HTTP requests through a WSGI app without opening a socket."""

import io
from urllib.parse import unquote, urlsplit

import requests


def make_wsgi_requester(app):
    def request_through_wsgi(method, url, params=None, timeout=5, **kwargs):
        prepared = requests.Request(method=method, url=url, params=params,
                                    **kwargs).prepare()
        address = urlsplit(prepared.url)
        body = prepared.body or b""
        if isinstance(body, str):
            body = body.encode()
        environ = {
            "REQUEST_METHOD": method, "PATH_INFO": unquote(address.path),
            "QUERY_STRING": address.query, "SERVER_NAME": address.hostname or "test",
            "SERVER_PORT": str(address.port or 80), "SERVER_PROTOCOL": "HTTP/1.1",
            "CONTENT_LENGTH": str(len(body)),
            "CONTENT_TYPE": prepared.headers.get("Content-Type", ""),
            "wsgi.input": io.BytesIO(body), "wsgi.errors": io.StringIO(),
            "wsgi.url_scheme": address.scheme, "wsgi.version": (1, 0),
            "wsgi.multithread": False, "wsgi.multiprocess": False,
            "wsgi.run_once": False,
        }
        for key, value in prepared.headers.items():
            environ["HTTP_" + key.upper().replace("-", "_")] = value
        captured = {}

        def start_response(status, headers, exc_info=None):
            captured["status"] = int(status.split()[0])
            captured["headers"] = headers

        content = b"".join(app(environ, start_response))
        response = requests.Response()
        response.status_code = captured["status"]
        response.url = prepared.url
        response._content = content
        response.headers = requests.structures.CaseInsensitiveDict(captured["headers"])
        return response

    return request_through_wsgi
