"""How the generator reaches, resets and (optionally) starts a system under test.

The search code must not know which framework or demo application it tests.
Everything SUT-specific lives in ``SutConfig``:

* ``base_url``: where HTTP requests go.
* ``openapi``: an URL path on the SUT (``/openapi.json``), an absolute URL or a
  local file. Frameworks without generated documents can ship a static file.
* ``reset_path`` and ``reset_scope``: a POST endpoint that restores the initial
  state before each candidate, and the path prefixes whose operations need it.
  An empty scope means every operation; ``reset_path=None`` means no reset.
* ``start_command`` and ``ready_path``: optional command that starts the SUT;
  ``{port}`` is replaced with a free port and ``{python}`` with the current
  interpreter.

Configuration comes from a JSON file named by ``RESTTEST_CONFIG`` or, without
it, from the built-in demo defaults plus ``RESTTEST_BASE_URL``.
"""

import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import requests


DEMO_RESET_SCOPE = ("/resources", "/orders", "/checkout", "/shipments")


@dataclass(frozen=True)
class SutConfig:
    base_url: str = "http://127.0.0.1:8000"
    openapi: str = "/openapi.json"
    reset_path: str | None = "/__reset"
    reset_scope: tuple[str, ...] = DEMO_RESET_SCOPE
    start_command: tuple[str, ...] = ()
    ready_path: str | None = None
    working_directory: str | None = None
    environment: dict = field(default_factory=dict)
    auth: dict | None = None   # login settings, see src/sut/auth.py
    # Optional GET endpoint listing every measured line id ({"lines": [...]}),
    # so lines of functions never reached still count as uncovered targets.
    line_catalog_path: str | None = None

    def reset_path_for(self, operation):
        """Return the reset endpoint to call before a candidate for ``operation``."""
        if self.reset_path is None:
            return None
        if not self.reset_scope:
            return self.reset_path
        path = operation["path"]
        for prefix in self.reset_scope:
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                return self.reset_path
        return None

    def openapi_location(self):
        """Return ``("url", url)`` or ``("file", path)`` for the OpenAPI source."""
        if self.openapi.startswith(("http://", "https://")):
            return "url", self.openapi
        if self.openapi.startswith("/"):
            return "url", self.base_url + self.openapi
        path = Path(self.openapi)
        if not path.is_absolute() and self.working_directory:
            path = Path(self.working_directory) / path
        return "file", str(path)


DEMO_CONFIG = SutConfig()


def load_config(path=None, environ=None):
    """Read a JSON configuration file, or return demo defaults."""
    environ = os.environ if environ is None else environ
    path = path or environ.get("RESTTEST_CONFIG")
    if not path:
        base_url = environ.get("RESTTEST_BASE_URL")
        return replace(DEMO_CONFIG, base_url=base_url) if base_url else DEMO_CONFIG
    path = Path(path).resolve()
    data = json.loads(path.read_text())
    unknown = set(data) - set(SutConfig.__dataclass_fields__)
    if unknown:
        raise ValueError(f"Unknown SUT configuration keys: {sorted(unknown)}")
    data.setdefault("working_directory", str(path.parent))
    if "reset_scope" in data:
        data["reset_scope"] = tuple(data["reset_scope"])
    if "start_command" in data:
        data["start_command"] = tuple(data["start_command"])
    config = SutConfig(**data)
    if environ.get("RESTTEST_BASE_URL"):
        config = replace(config, base_url=environ["RESTTEST_BASE_URL"])
    return config


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@contextmanager
def running_sut(config, log=None, ready_timeout=10.0):
    """Start ``config.start_command`` if given and yield the reachable config.

    Without a start command the SUT is assumed to be running already.
    """
    if not config.start_command:
        yield config
        return
    port = _free_port()
    config = replace(config, base_url=config.base_url.replace("{port}", str(port)))
    command = [part.replace("{port}", str(port)).replace("{python}", sys.executable)
               for part in config.start_command]
    process = subprocess.Popen(
        command, cwd=config.working_directory,
        env={**os.environ, **config.environment, "PORT": str(port)},
        stdout=log or subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        ready_url = config.base_url + (config.ready_path or (
            config.openapi if config.openapi.startswith("/") else "/"))
        deadline = time.monotonic() + ready_timeout
        while True:
            if process.poll() is not None:
                raise RuntimeError(f"SUT exited before becoming ready: {command}")
            try:
                if requests.get(ready_url, timeout=0.2).status_code < 500:
                    break
            except requests.RequestException:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"SUT did not become ready at {ready_url}")
            time.sleep(0.1)
        yield config
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
