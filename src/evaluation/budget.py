"""Shared HTTP request budget for discovery, probes and search."""

from dataclasses import dataclass


class RequestBudgetExceeded(RuntimeError):
    """Raised before a candidate would exceed the HTTP request budget."""


@dataclass
class RequestCounter:
    sent: int = 0
    limit: int | None = None

    def __post_init__(self):
        if self.sent < 0 or (self.limit is not None and self.limit < 1):
            raise ValueError("Request counts must be nonnegative and limits positive")
        if self.limit is not None and self.sent > self.limit:
            raise ValueError("Requests already sent exceed the limit")

    @property
    def remaining(self):
        return None if self.limit is None else self.limit - self.sent

    def ensure(self, amount=1):
        if amount < 0:
            raise ValueError("Request amount cannot be negative")
        if self.limit is not None and self.sent + amount > self.limit:
            raise RequestBudgetExceeded(
                f"HTTP request budget exhausted: {self.sent}/{self.limit}; "
                f"next candidate needs {amount}"
            )

    def record_attempt(self):
        self.ensure()
        self.sent += 1
