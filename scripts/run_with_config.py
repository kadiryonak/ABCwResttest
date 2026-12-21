"""Start a SUT from its resttest.json, run the generator against it, stop it.

Usage: venv/bin/python scripts/run_with_config.py examples/wsgi_inventory/resttest.json
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.sut.sut_config import load_config, running_sut  # noqa: E402


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    config_path = Path(sys.argv[1]).resolve()
    config = load_config(config_path, environ={})
    log_path = ROOT / "run-with-config.log"
    with log_path.open("w") as log, running_sut(config, log=log) as live:
        env = {**os.environ, "RESTTEST_CONFIG": str(config_path),
               "RESTTEST_BASE_URL": live.base_url}
        result = subprocess.run([sys.executable, "-m", "src.main"], cwd=ROOT, env=env,
                                capture_output=True, text=True)
        log.write(result.stdout + result.stderr)
    if result.returncode:
        raise SystemExit(f"Search failed; see {log_path}")
    for line in result.stdout.splitlines():
        if line.startswith(("Evaluations:", "HTTP requests", "Covered branches:",
                            "Uncovered branches:")):
            print(line)
    print(f"Full log: {log_path}")


if __name__ == "__main__":
    main()
