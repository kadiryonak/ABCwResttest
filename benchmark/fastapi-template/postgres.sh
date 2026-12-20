#!/usr/bin/env bash
# Start or stop the throw-away PostgreSQL used by the benchmark (Podman or Docker).
# Usage: ./postgres.sh start | stop | status
set -euo pipefail

NAME=resttest-fastapi-template-db
PORT=${POSTGRES_PORT:-54329}
PASSWORD=${POSTGRES_PASSWORD:-resttest-benchmark}
ENGINE=$(command -v podman || command -v docker)

case "${1:-start}" in
  start)
    if ! "$ENGINE" container exists "$NAME" 2>/dev/null; then
      "$ENGINE" run -d --name "$NAME" -p "127.0.0.1:${PORT}:5432" \
        -e POSTGRES_PASSWORD="$PASSWORD" -e POSTGRES_DB=app \
        docker.io/library/postgres:17-alpine >/dev/null
    else
      "$ENGINE" start "$NAME" >/dev/null
    fi
    for _ in $(seq 1 30); do
      if "$ENGINE" exec "$NAME" pg_isready -U postgres -d app >/dev/null 2>&1; then
        echo "PostgreSQL ready on 127.0.0.1:${PORT}"; exit 0
      fi
      sleep 1
    done
    echo "PostgreSQL did not become ready" >&2; exit 1 ;;
  stop)
    "$ENGINE" rm -f "$NAME" >/dev/null && echo "PostgreSQL removed" ;;
  status)
    "$ENGINE" ps -a --filter "name=$NAME" ;;
  *)
    echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
