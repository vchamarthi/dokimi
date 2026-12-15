# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Versioned, offline vendor guidance contracts used by inspect, scan and reach."""

from __future__ import annotations

import re
from dataclasses import dataclass
from collections.abc import Iterator, Sequence
from datetime import date
from functools import cache
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import yaml

from dokimi.artifacts import schema_errors
from dokimi.digest_entries import children_matching
from dokimi.files import InputError
from dokimi.yaml_unique import load_unique_keys

PACKS = Path(__file__).with_name("packs")


@dataclass(frozen=True)
class Rule:
    vendor: str
    pattern: re.Pattern[str]
    data: dict[str, Any]
    cadence: int

    def match(self, path: str) -> re.Match[str] | None:
        return self.pattern.fullmatch(path)

    def applies(self, path: str, files: set[str]) -> bool:
        """Exclude a fallback when a preferred file exists in its directory or ancestors."""
        if "unless" not in self.data:
            return True
        directory = PurePosixPath(path).parent
        return not any((parent / other).as_posix() in files
                       for other in self.data.get("unless", ()) for parent in (directory, *directory.parents))

    def stale(self, today: date) -> bool:
        return (today - date.fromisoformat(self.data["verified"])).days > self.cadence


def read_pack(path: Path) -> dict[str, Any]:
    try:
        data = load_unique_keys(path.read_text(encoding="utf-8"))
        errors = schema_errors("vendor_rules.v1", data)
        if errors:
            raise ValueError("; ".join(errors))
        for rule in data["rules"]:
            date.fromisoformat(rule["verified"])
            re.compile(rule["pattern"])
            section = data["sources"][rule["source"]]["passages"]
            if not any(rule["quote"] in line for line in section):
                raise ValueError(f"unattested quote for {rule['id']}")
        if len({r["id"] for r in data["rules"]}) != len(data["rules"]):
            raise ValueError("duplicate rule id")
    except (OSError, KeyError, ValueError, re.error, yaml.YAMLError) as exc:
        raise InputError(f"{path.name}: {exc}") from exc
    return data


@cache
def packs() -> dict[str, dict[str, Any]]:
    return {path.stem: read_pack(path) for path in children_matching(PACKS, "*.yaml")}


@cache
def rules() -> tuple[Rule, ...]:
    return tuple(Rule(vendor, re.compile(rule["pattern"]), rule, pack["cadence_days"])
                 for vendor, pack in packs().items() for rule in pack["rules"])


def matches(files: Sequence[str], repository: str | None = None) -> Iterator[tuple[str, Rule, re.Match[str]]]:
    """Yield host-specific records. Catalog contracts require the catalog's repository identity."""
    paths = set(files)
    repo = urlsplit((repository or "").replace("git@github.com:", "https://github.com/", 1).rstrip("/"))
    identity = repo.path.strip("/").removesuffix(".git").lower() if repo.hostname == "github.com" else ""
    eligible = [rule for rule in rules() if "repository" not in rule.data
                or identity == rule.data["repository"]]
    for path in files:
        found = [(rule, match) for rule in eligible if (match := rule.match(path))
                 and path not in rule.data.get("exclude", ()) and rule.applies(path, paths)]
        for rule, match in found:
            if rule.data.get("standard") and any(other.data.get("overrides_standard") for other, _ in found):
                continue
            yield path, rule, match
