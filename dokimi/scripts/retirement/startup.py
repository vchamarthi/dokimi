# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Enable per-process coverage before the application starts."""

import atexit
import os
from pathlib import Path

import coverage


def start():
    """Called at Python startup, before the product or test suite is imported."""
    root = Path(os.environ["RETIRE_ROOT"])
    include = ["dokimi/dokimi/*", "dokimi/cli.py", "dokimi/scripts/*", "ci/*", ".github/scripts/*"]
    parent = os.environ.get("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0]
    cov = coverage.Coverage(
        data_file=os.environ["RETIRE_COVERAGE"], data_suffix=True, config_file=False,
        include=[str(root / pattern) for pattern in include],
        omit=[str(root / "dokimi/scripts/retirement/*")],
    )
    cov.set_option("run:disable_warnings", ["no-data-collected"])
    cov.start()
    cov.switch_context(parent)

    def save():
        cov.stop()
        cov.save()

    atexit.register(save)
