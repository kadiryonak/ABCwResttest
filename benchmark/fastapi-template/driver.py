"""Test driver for the FastAPI full-stack template backend.

The application code under ``backend/app`` is an unmodified copy of the
RESTestBench snapshot. This driver only adds what a test generator needs, in
the same role as an EvoMaster driver:

* ``GET /__health``: readiness probe.
* ``POST /__reset``: empties all tables and restores the seeded superuser, so
  every candidate starts from the same database state.
* ``GET /__lines``: every measured line id of the ``app`` package.
* ``ASGITelemetryMiddleware``: sends per-request telemetry in a response header.

Line coverage needs no change to the application: ``monitor_packages("app")``
is installed before ``app`` is imported (see src/instrumentation/packages.py).

Usage: ``python driver.py <port>`` (PostgreSQL must already be running; see
``postgres.sh``).
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE / "backend"
REPOSITORY_ROOT = HERE.parent.parent

# Local, throw-away benchmark settings. Values set in the environment win.
DEFAULT_SETTINGS = {
    "PROJECT_NAME": "Full Stack FastAPI Project",
    "ENVIRONMENT": "local",
    "SECRET_KEY": "resttest-benchmark-secret-key",
    "FIRST_SUPERUSER": "admin@example.com",
    "FIRST_SUPERUSER_PASSWORD": "password123",
    "POSTGRES_SERVER": "127.0.0.1",
    "POSTGRES_PORT": "54329",
    "POSTGRES_USER": "postgres",
    "POSTGRES_PASSWORD": "resttest-benchmark",
    "POSTGRES_DB": "app",
}
for key, value in DEFAULT_SETTINGS.items():
    os.environ.setdefault(key, value)

sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(REPOSITORY_ROOT))

from src.instrumentation import (ASGITelemetryMiddleware, monitor_packages,  # noqa: E402
                                 monitored_modules)

# Must run before anything imports ``app``.
ALREADY_IMPORTED = monitor_packages("app", root=BACKEND)
if ALREADY_IMPORTED:
    raise RuntimeError(f"Imported before monitoring started: {ALREADY_IMPORTED}")

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlmodel import Session  # noqa: E402

from app.core.db import engine, init_db  # noqa: E402
from app.main import app as application  # noqa: E402


def migrate():
    """Bring the schema to the latest Alembic revision, as the template does."""
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND / "app" / "alembic"))
    command.upgrade(config, "head")


def seed_rows():
    """Create the superuser once and remember its row for fast resets.

    Hashing the password with bcrypt is slow, so the row is copied instead of
    calling ``init_db`` on every reset.
    """
    with Session(engine) as session:
        init_db(session)
    with engine.connect() as connection:
        return [dict(row._mapping) for row in connection.execute(text('SELECT * FROM "user"'))]


def reset_database(rows):
    with engine.begin() as connection:
        connection.execute(text('TRUNCATE TABLE item, "user" RESTART IDENTITY CASCADE'))
        for row in rows:
            columns = ", ".join(f'"{name}"' for name in row)
            values = ", ".join(f":{name}" for name in row)
            connection.execute(text(f'INSERT INTO "user" ({columns}) VALUES ({values})'), row)


migrate()
SEED_ROWS = seed_rows()
reset_database(SEED_ROWS)

driver_routes = FastAPI()


@driver_routes.get("/__health")
def health():
    return {"status": "ok"}


@driver_routes.get("/__lines")
def lines():
    return {"lines": sorted({line for ids in monitored_modules().values() for line in ids})}


@driver_routes.post("/__reset")
def reset():
    reset_database(SEED_ROWS)
    return {"reset": True}


# Driver routes are tried first; everything else goes to the original app.
application.router.routes[:0] = driver_routes.router.routes
app = ASGITelemetryMiddleware(application)


if __name__ == "__main__":
    import uvicorn

    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
