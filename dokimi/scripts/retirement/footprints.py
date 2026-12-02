# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Measure the package, CLI and repository tooling by test. Run from the project directory."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import coverage

from source import inputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    output = args.output.resolve()
    root = Path(__file__).resolve().parents[3]
    output.mkdir(parents=True, exist_ok=True)
    reports = output / "phases"
    reports.mkdir()
    metadata = {"input": inputs(root), "root": str(root), "python": sys.version,
                "pytest_args": args.pytest_args}
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="retire-coverage-") as work:
        scratch = Path(work)
        hook = scratch / "sitecustomize.py"
        hook.write_text(
            "from importlib.util import find_spec\n"
            "if find_spec('coverage') is not None:\n"
            "    from retirement.startup import start\n"
            "    start()\n", encoding="utf-8",
        )
        env = os.environ.copy()
        env.update(
            RETIRE_ROOT=str(root), RETIRE_COVERAGE=str(scratch / ".coverage"),
            RETIRE_REPORTS=str(reports),
            PYTHONPATH=os.pathsep.join([work, str(root / "dokimi/scripts"), env.get("PYTHONPATH", "")]),
        )
        cmd = [sys.executable, "-m", "pytest", "-p", "retirement.trace", *args.pytest_args]
        code = subprocess.run(cmd, cwd=root / "dokimi", env=env, check=False).returncode
        cov = coverage.Coverage(data_file=str(output / "footprints.sqlite"), config_file=False)
        combine(cov, scratch)
        cov.save()
    metadata.update(exit=code, seconds=round(time.monotonic() - started, 3))
    (output / "baseline.json").write_text(json.dumps(metadata), encoding="utf-8")
    return code


def combine(cov, scratch):
    parts = sorted(scratch.glob(".coverage.*"))
    if not parts:
        raise ValueError("no Python process wrote coverage")
    for part in parts:
        data = coverage.CoverageData(basename=str(part))
        data.read()
        cov.get_data().update(data)


if __name__ == "__main__":
    sys.exit(main())
