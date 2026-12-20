"""Start Uvicorn, run real HTTP smoke and ABC, then stop the server."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import requests


ROOT = Path(__file__).resolve().parents[1]


def run_step(args, env, log_path):
    result = subprocess.run(
        [sys.executable, *args], cwd=ROOT, env=env,
        capture_output=True, text=True,
    )
    with log_path.open("a") as output:
        output.write(f"\n{' '.join(args)} OUTPUT\n")
        output.write(result.stdout)
        output.write(result.stderr)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise RuntimeError(
            f"{' '.join(args)} failed (exit {result.returncode}); "
            f"see {log_path}\n" + "\n".join(detail[-15:])
        )
    return result.stdout


def wait_for_server(base_url, process):
    for _ in range(50):
        if process.poll() is not None:
            raise RuntimeError("Uvicorn exited before becoming ready; see live-check.log")
        try:
            if requests.get(base_url + "/openapi.json", timeout=0.2).status_code == 200:
                return
        except requests.RequestException:
            pass
        time.sleep(0.1)
    raise TimeoutError("Uvicorn did not become ready")


def main():
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = available.getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"
    env = {**os.environ, "RESTTEST_BASE_URL": base_url}
    log_path = ROOT / "live-check.log"

    with log_path.open("w") as log:
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "examples.fastapi_demo.api:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            wait_for_server(base_url, server)
            smoke_output = run_step(["scripts/http_smoke.py"], env, log_path)
            print(smoke_output.strip())
            search_output = run_step(["-m", "src.main"], env, log_path)
            lines = search_output.splitlines()
            for label in ("Evaluations:", "Covered branches:", "Uncovered branches:"):
                print(next(line for line in lines if line.startswith(label)))
            print(f"Full log: {log_path}")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()
