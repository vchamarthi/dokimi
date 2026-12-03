# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Coverage and exact pytest node IDs for a retirement baseline (including Python children)."""

import json
import os
from pathlib import Path

import coverage
import pytest

_encode = json.dumps


def pytest_configure(config):
    global _stream
    directory = Path(os.environ["RETIRE_REPORTS"])
    _stream = (directory / f"{os.getpid()}.jsonl").open("a", encoding="utf-8")
    config.add_cleanup(_stream.close)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    if os.environ.get("RETIRE_READERS_ONLY") == "1":
        return (yield)
    cov = coverage.Coverage.current()
    if cov is None:
        raise RuntimeError("retirement trace did not start in the pytest worker")
    cov.switch_context(item.nodeid)
    try:
        return (yield)
    finally:
        cov.switch_context("")


def pytest_runtest_logreport(report):
    row = [report.nodeid, report.when, report.outcome, report.duration, list(report.keywords)]
    _stream.write(_encode(row) + "\n")
