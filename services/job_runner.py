# -*- coding: utf-8 -*-
"""Run a scheduled command and publish a health artifact based on real exit state."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.job_health import job_run


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job", required=True)
    parser.add_argument("--artifact")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise SystemExit("command is required after --")
    with job_run(args.job) as state:
        completed = subprocess.run(command, cwd=ROOT, check=False)
        state["exit_code"] = completed.returncode
        if args.artifact:
            artifact = Path(args.artifact)
            state["artifact"] = str(artifact)
            state["artifact_exists"] = artifact.exists()
            if not artifact.exists():
                raise RuntimeError(f"expected artifact was not generated: {artifact}")
        if completed.returncode != 0:
            raise RuntimeError(f"command exited with {completed.returncode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

