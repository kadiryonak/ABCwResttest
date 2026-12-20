"""Log in to the SUT and attach the credential to secured actions.

The tool cannot guess valid credentials, so they come from the SUT
configuration (as EvoMaster takes them from its driver)::

    "auth": {
      "login": {"method": "POST", "path": "/api/v1/login/access-token",
                "form": {"username": "admin@example.com", "password": "..."}},
      "token_path": ["access_token"],
      "header": "Authorization",
      "scheme": "Bearer",
      "refresh": "once"
    }

``login`` may carry ``json`` or ``form``. The token is read from the login
response at ``token_path`` and sent as ``<header>: <scheme> <token>`` on every
action whose operation is secured in OpenAPI (``action["auth"] is True``).

``refresh`` is ``"once"`` (log in at the first secured action and reuse the
token) or ``"after_reset"`` (log in again after every reset, for SUTs whose
reset invalidates sessions). Login requests count against the HTTP budget.
"""

import requests


AUTH_KEYS = {"login", "token_path", "header", "scheme", "refresh"}
REFRESH_MODES = ("once", "after_reset")


class AuthenticationError(RuntimeError):
    """The configured login did not return a token."""


class TokenAuthenticator:
    def __init__(self, settings, base_url, request_counter=None):
        unknown = set(settings) - AUTH_KEYS
        if unknown:
            raise ValueError(f"Unknown auth configuration keys: {sorted(unknown)}")
        self.login = settings["login"]
        self.token_path = list(settings.get("token_path", ["access_token"]))
        self.header = settings.get("header", "Authorization")
        self.scheme = settings.get("scheme", "Bearer")
        self.refresh = settings.get("refresh", "once")
        if self.refresh not in REFRESH_MODES:
            raise ValueError(f"auth.refresh must be one of {REFRESH_MODES}")
        self.base_url = base_url
        self.request_counter = request_counter
        self.logins = 0
        self._token = None

    def login_cost(self, resets):
        """HTTP requests the next secured action may spend on logging in."""
        return int(self._token is None or (resets and self.refresh == "after_reset"))

    def after_reset(self):
        if self.refresh == "after_reset":
            self._token = None

    def headers(self):
        if self._token is None:
            self._token = self._log_in()
        value = f"{self.scheme} {self._token}" if self.scheme else self._token
        return {self.header: value}

    def apply(self, kwargs):
        """Add the credential to request ``kwargs`` unless the action set the header."""
        headers = dict(kwargs.get("headers") or {})
        if not any(name.lower() == self.header.lower() for name in headers):
            headers.update(self.headers())
        kwargs["headers"] = headers
        return kwargs

    def _log_in(self):
        if self.request_counter is not None:
            self.request_counter.ensure(1)
            self.request_counter.record_attempt()
        kwargs = {"method": self.login.get("method", "POST"),
                  "url": self.base_url + self.login["path"], "timeout": 5}
        if "json" in self.login:
            kwargs["json"] = self.login["json"]
        if "form" in self.login:
            kwargs["data"] = self.login["form"]
        response = requests.request(**kwargs)
        self.logins += 1
        if response.status_code >= 400:
            raise AuthenticationError(
                f"Login {kwargs['method']} {self.login['path']} returned {response.status_code}")
        token = response.json()
        try:
            for key in self.token_path:
                token = token[key]
        except (KeyError, IndexError, TypeError) as exc:
            raise AuthenticationError(f"No token at {self.token_path} in login response") from exc
        return token


def authenticator_for(config, request_counter=None):
    settings = getattr(config, "auth", None)
    return TokenAuthenticator(settings, config.base_url, request_counter) if settings else None
