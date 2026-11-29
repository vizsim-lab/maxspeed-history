"""Locating and running the external programs the pipeline drives."""

import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def osmium():
    path = shutil.which("osmium")
    if not path:
        raise SystemExit("osmium (osmium-tool) not found on PATH — apt install osmium-tool")
    return path


def manby():
    # Installed as a console script into the same environment as this package.
    candidate = Path(sys.executable).parent / "manby"
    if candidate.is_file():
        return str(candidate)
    path = shutil.which("manby")
    if not path:
        raise SystemExit("manby not found — uv sync installs it")
    return path


def run(cmd, ok=(0,), **kwargs):
    """Run a command, echoing it, and fail with its output unless its exit code is in `ok`."""
    printable = " ".join(str(c) for c in cmd)
    print(f"$ {printable}", flush=True)
    result = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kwargs)
    if result.returncode not in ok:
        sys.stderr.write(result.stdout[-4000:])
        sys.stderr.write(result.stderr[-4000:])
        raise SystemExit(f"command failed ({result.returncode}): {printable}")
    return result
