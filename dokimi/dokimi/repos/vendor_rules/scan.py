# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Check vendor guidance in the original snapshot, including frontmatter stripped by L0."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import PurePosixPath
from typing import Any

import yaml

from dokimi.frontmatter import parse_frontmatter_strict

from ..source import RepoTree
from . import Rule, matches, packs


def _metadata(data: dict, text: str) -> tuple[dict, str]:
    if data.get("syntax") == "json":
        content = json.loads(text)
        if not isinstance(content, dict):
            raise ValueError("expected a JSON object")
        return content, ""
    return parse_frontmatter_strict(text)


def _field_issues(data: dict, meta: dict, path: PurePosixPath) -> list[str]:
    if any(meta.get(key) != value for key, value in data.get("when_field", {}).items()):
        return []
    fields = data.get("fields", ())
    required = data.get("required_keys", fields)
    out = [f"Add required field {key}." for key in required if key not in meta and key not in fields]
    for key in fields:
        if key not in required and key not in meta:
            continue
        value = meta.get(key)
        if key in data.get("list_fields", ()) and isinstance(value, list):
            if value and all(isinstance(item, str) and item.strip() for item in value):
                continue
        if not isinstance(value, str) or not value.strip():
            out.append(f"Set {key} to a nonempty string.")
    for key, limit in data.get("limits", {}).items():
        if isinstance(meta.get(key), str) and len(meta[key]) > limit:
            out.append(f"Shorten {key} to {limit} characters.")
    if data.get("match_name") and meta.get("name") and meta["name"] != path.parent.name:
        out.append(f"Use the skill directory name {path.parent.name!r} in the name field.")
    return out


def _issues(rule: Rule, path: str, text: str, paths: set[str]) -> list[str]:
    data = rule.data
    rel = PurePosixPath(path)
    out = [data["advice"]] if "advice" in data else []
    if data.get("max_bytes") and len(text.encode("utf-8", errors="surrogatepass")) > data["max_bytes"]:
        out.append(f"Reduce the file to {data['max_bytes']} bytes or fewer so it can load.")

    if not any(key in data for key in ("fields", "syntax", "choices")):
        return out
    try:
        meta, body = _metadata(data, text)
    except (ValueError, yaml.YAMLError, RecursionError) as exc:
        return out + [f"Repair the metadata: {str(exc).splitlines()[0]}"]
    if data.get("syntax") == "frontmatter" and body == text.lstrip("\ufeff"):
        out.append("Add a complete YAML frontmatter block before the instructions.")
    out.extend(f"Set {key} to one of {', '.join(choices)}." for key, choices in data.get("choices", {}).items()
               if key in meta and meta[key] not in choices)
    out.extend(_field_issues(data, meta, rel))
    if data.get("max_body_lines") and len(body.splitlines()) > data["max_body_lines"]:
        out.append(f"Keep the skill body within {data['max_body_lines']} lines.")
    out.extend(f"Include {name} beside the skill." for name in data.get("companions", ())
               if (rel.parent / name).as_posix() not in paths)
    return out


def _budget_notes(selected: dict, texts: dict[str, str]) -> dict[str, str]:
    """Evaluate the default startup chain at each represented working directory."""
    result = {}
    for (vendor, directory), (path, rule) in selected.items():
        parents = (*reversed(directory.parents), directory)
        chain = [selected[vendor, parent][0] for parent in parents if (vendor, parent) in selected]
        size = sum(len(texts[file].encode("utf-8", errors="surrogatepass")) for file in chain)
        if size > rule.data["budget"]:
            result[path] = (f"The default {rule.data['budget']}-byte instruction budget is exceeded "
                            f"at {directory} ({size} bytes across {', '.join(chain)}). "
                            f"{rule.data['budget_advice']}")
    return result


def scan_rules(tree: RepoTree, repository: str | None, today: date) -> dict[str, Any]:
    files = tree.files()
    paths = set(files)
    found = list(matches(files, repository))
    skipped: dict[str, str] = {}
    texts = tree.read_many(sorted({path for path, _, _ in found}), max_bytes=5 * 1024 * 1024, skipped=skipped)
    selected: dict = {}
    records = []
    for path, rule, _ in found:
        data = rule.data
        evidence = packs()[rule.vendor]["sources"][data["source"]]
        notes = ([f"File could not be checked: {skipped.get(path, 'unreadable')}"] if path not in texts
                 else _issues(rule, path, texts[path], paths))
        if "budget" in data and texts.get(path, "").strip():
            key = (rule.vendor, PurePosixPath(path).parent)
            if key not in selected or data["budget_rank"] < selected[key][1].data["budget_rank"]:
                selected[key] = (path, rule)
        if rule.stale(today):
            notes.append(f"unverified since {data['verified']}")
        records.append(dict(vendor=rule.vendor, path=path, rule=data["id"], source=evidence["url"], suggestions=notes,
                            guidance=(data.get("recognized", True) and data["scope"] != "capability"
                                      and path.endswith((".md", ".mdc", ".txt")))))
    budgets = _budget_notes(selected, texts)
    for (vendor, _), (path, rule) in selected.items():
        if path in budgets:
            next(r for r in records if (r["vendor"], r["path"], r["rule"]) == (vendor, path, rule.data["id"]))[
                "suggestions"].append(budgets[path])
    targets = {r.vendor for path, r, _ in found if _targets(r, path)}
    return {"targets": sorted(targets), "compatible_vendors": sorted({r["vendor"] for r in records}),
            "files": records}


def _targets(rule: Rule, path: str) -> bool:
    pattern = packs()[rule.vendor].get("target_pattern")
    return bool(re.fullmatch(pattern, path) if pattern else rule.data.get("standard") or rule.data.get("repository"))
