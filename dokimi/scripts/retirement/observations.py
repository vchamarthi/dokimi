# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Write individual test results even when a mutant causes several failures."""

import json
import os
from pathlib import Path

_reports: dict[str, dict[str, str]] = {}


def pytest_collection_modifyitems(config, items):
    selected = set(json.loads(Path(os.environ["RETIRE_SELECTED"]).read_text(encoding="utf-8")))
    keep, drop = [], []
    for item in items:
        (keep if item.nodeid in selected else drop).append(item)
    config.hook.pytest_deselected(items=drop)
    items[:] = keep


def pytest_runtest_logreport(report):
    outcome = report.outcome
    if report.failed and "Failed: Timeout (" in str(report.longrepr):
        outcome = "timeout"
    _reports.setdefault(report.nodeid, {})[report.when] = outcome


def pytest_sessionfinish(session, exitstatus):
    Path(os.environ["RETIRE_OBSERVATIONS"]).write_text(json.dumps(_reports), encoding="utf-8")
