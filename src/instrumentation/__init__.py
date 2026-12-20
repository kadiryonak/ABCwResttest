"""Public instrumentation interface."""

from .adapters import (
    TELEMETRY_HEADER,
    ASGITelemetryMiddleware,
    WSGITelemetryMiddleware,
    encode_telemetry,
    telemetry_snapshot,
)
from .lines import get_line_catalog, get_line_scores, reset_line_coverage
from .packages import monitor_packages, monitored_modules
from .ast_transform import instrument_branches, instrument_comparisons
from .runtime import (
    get_branch_catalog,
    get_branch_distances,
    get_branch_prerequisites,
    reset_branch_distances,
)

__all__ = [
    "ASGITelemetryMiddleware",
    "TELEMETRY_HEADER",
    "WSGITelemetryMiddleware",
    "encode_telemetry",
    "get_branch_distances",
    "get_branch_catalog",
    "get_branch_prerequisites",
    "get_line_catalog",
    "get_line_scores",
    "instrument_branches",
    "instrument_comparisons",
    "reset_branch_distances",
    "monitor_packages",
    "monitored_modules",
    "reset_line_coverage",
    "telemetry_snapshot",
]
