# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Instruction files coding harnesses read, and the part of the tree each one applies to.

The table is what each harness documents, not what a given version does: ``repo reach``
measures that. Every rule that matches a path gives its own record, so ``AGENTS.md`` and
``CLAUDE.md`` at the root are two records, and a nested ``CLAUDE.md`` is path-scoped.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any

from ..vendor_rules import Rule, matches

LARGE_INSTRUCTION_BYTES = 200_000  # a file this big costs a session a large share of its context

@dataclass
class Instruction:
    path: str
    harnesses: list[str]
    scope: str
    activation: str
    directory: str | None = None
    mode: str | None = None
    legacy: bool = False
    local_private: bool = False
    size_bytes: int | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "harnesses": self.harnesses, "scope": self.scope, "activation": self.activation,
                "directory": self.directory, "mode": self.mode, "legacy": self.legacy,
                "local_private": self.local_private, "size_bytes": self.size_bytes, "notes": self.notes}


def _entry(rule: Rule, path: str, match: re.Match[str]) -> Instruction:
    data = rule.data
    scope, activation = data["scope"], data["activation"]
    directory = None
    if data.get("directory") == "parent":
        directory = posixpath.dirname(path) or "."
    elif data.get("directory") == "capture":
        directory = match["parent"]
    if data.get("nested") and "/" in path:
        scope, activation, directory = "path-specific", "path-scoped", posixpath.dirname(path)
    return Instruction(path, [rule.vendor], scope, activation, directory, match.groupdict().get("mode"),
                       data.get("legacy", scope == "legacy"), scope == "local-private",
                       notes=[data["note"]] if "note" in data else [])


def detect_instructions(files: list[str], sizes: dict[str, int] | None = None) -> list[Instruction]:
    """Combine vendors that document the same scope, retaining divergent scopes as separate records."""
    entries: dict[tuple, Instruction] = {}
    for path, rule, match in matches(files):
        if not rule.data.get("recognized", True):
            continue
        item = _entry(rule, path, match)
        key = (path, item.scope, item.activation, item.directory, item.mode, item.legacy)
        if key in entries:
            entries[key].harnesses.append(rule.vendor)
            continue
        item.size_bytes = (sizes or {}).get(path)
        if item.size_bytes is not None and item.size_bytes > LARGE_INSTRUCTION_BYTES:
            item.notes.append(f"{item.size_bytes} bytes: loading it costs a large share of a session's context")
        entries[key] = item
    return sorted(entries.values(), key=lambda item: (item.path, item.scope))
