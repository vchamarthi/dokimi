# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Built-in test runners named by literal GitHub Actions shell steps."""

from __future__ import annotations

import ast
import posixpath
import re
from collections.abc import Iterator
from typing import Any

import yaml

from dokimi.repos.l0.core import Scan
from dokimi.repos.l0.workflows import runnable

from .files import is_generated

_WORDS = re.compile(r"[\w./:@=,+-]+(?:[ \t]+[\w./:@=,+-]+)*")


def _unittest_script(text: str) -> bool:
    try:
        body = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError):
        return False
    modules = {a.asname or a.name for stmt in body if isinstance(stmt, ast.Import)
               for a in stmt.names if a.name == "unittest"}
    for stmt in body:
        match stmt:
            case ast.If(test=ast.Compare(left=ast.Name(id="__name__"), ops=[ast.Eq()],
                                        comparators=[ast.Constant(value="__main__")]), body=guarded):
                for expr in guarded:
                    match expr:
                        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=module), attr="main"))):
                            if module in modules:
                                return True
    return False


def _python_test(scan: Scan, words: list[str], uv_run: bool, directory: str) -> bool:
    if words and re.fullmatch(r"python(?:3(?:\.\d+)?)?", words[0]):
        if words[1:3] == ["-m", "unittest"]:
            return True
        words = words[1:]
    elif not uv_run:
        return False
    if not words or not words[0].endswith(".py"):
        return False
    script = posixpath.normpath(posixpath.join(directory, words[0]))
    return script in scan.file_set and not is_generated(script) and _unittest_script(scan.text(script))


def _runner(scan: Scan, command: str, directory: str) -> tuple[str, str] | None:
    command = command.strip()
    if not _WORDS.fullmatch(command):
        return None
    words = command.split()
    if any(arg in {"-h", "--help", "--version"} for arg in words):
        return None
    uv_run = words[:2] == ["uv", "run"]
    if uv_run:
        words = words[2:]
    if words[:2] == ["node", "--test"]:
        return "node", "node --test"
    return ("python", "unittest") if _python_test(scan, words, uv_run, directory) else None


def _mapping(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _defaults(owner: dict) -> dict:
    return _mapping(_mapping(owner.get("defaults")).get("run"))


def _steps(workflow: dict) -> Iterator[tuple[str, str]]:
    for raw_job in _mapping(workflow.get("jobs")).values():
        job = _mapping(raw_job)
        steps = job.get("steps")
        if not isinstance(steps, list):
            continue
        defaults = _defaults(workflow) | _defaults(job)
        for raw_step in steps:
            step = defaults | _mapping(raw_step)
            directory = step.get("working-directory", ".")
            if isinstance(step.get("run"), str) and isinstance(directory, str) and step.get("shell", "bash") in (
                "bash", "sh", "pwsh", "powershell", "cmd"
            ):
                yield step["run"], posixpath.normpath(directory)


def test_runners(scan: Scan) -> Iterator[tuple[str, str, str, str]]:
    """Yield ecosystem, workflow, runner and working directory. The commands are never executed."""
    paths = runnable(scan)
    scan.preload(paths)
    for path in paths:
        try:
            workflow = yaml.load(scan.text(path), Loader=yaml.BaseLoader)  # noqa: S506 - scalar values remain strings
        except (yaml.YAMLError, RecursionError):
            continue
        for command, directory in _steps(_mapping(workflow)):
            if directory not in scan.dir_set or not re.fullmatch(r"[\w./-]+", directory):
                continue
            if runner := _runner(scan, command, directory):
                yield runner[0], path, runner[1], directory
