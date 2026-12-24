"""The process ends although some worker threads never do."""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("structlog")

ROOT = Path(__file__).resolve().parents[1]

SCRIPT = """
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import main

def run(_argv):
    ThreadPoolExecutor(max_workers=1).submit(time.sleep, 60)
    print("panel closed")

main.ensure_ipc_available = main.check_config_path = main._warm_imports = lambda: None
main.start_ipc_server = lambda _logger: None
main.load_panel = lambda _server: SimpleNamespace(run=run, restart_requested={restart})
main.main()
"""


@pytest.mark.parametrize("restart, code", ((True, 10), (False, 0)))
def test_a_busy_worker_does_not_keep_the_process(restart, code):
    result = subprocess.run(
        [sys.executable, "-c", SCRIPT.format(restart=restart)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == code, result.stderr
    assert "panel closed" in result.stdout
