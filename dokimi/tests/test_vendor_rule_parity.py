# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The instruction inventory and sourced packs describe the same guidance families."""

from itertools import product
from re import _parser

import pytest

from dokimi.pattern_glob import match_posix_glob
from dokimi.repos.instruction_rules import RULES, detect_instructions, instruction_globs
from dokimi.repos.vendor_rules import matches, rules

# Catalog requirements and manifest/extension diagnostics do not claim harness instruction discovery.
PACK_EXCEPTIONS = {
    ("agent-skills", "skill"), ("amd", "skill"), ("nvidia", "skill"), ("nvidia", "catalog-path"),
    ("claude-code", "plugin"), ("gemini", "extension"),
    ("amazon-q", "extension"), ("cursor", "wrong-extension"),
}


def _regex_piece(op, value):
    """Bounded witnesses for each regex alternative, including nested paths."""
    if op is _parser.LITERAL:
        return [chr(value)]
    if op is _parser.ANY:
        return ["a", "a/b"]
    if op is _parser.NOT_LITERAL:
        return [c for c in ("a", "b") if ord(c) != value]
    if op is _parser.IN:
        if value[0][0] is _parser.NEGATE:
            return ["a", "b"]
        return [chr(v) for kind, v in value if kind is _parser.LITERAL]
    if op is _parser.SUBPATTERN:
        return _regex_samples(value[-1])
    if op is _parser.BRANCH:
        return [s for branch in value[1] for s in _regex_samples(branch)]
    if op in (_parser.MAX_REPEAT, _parser.MIN_REPEAT):
        minimum, maximum, child = value
        return ["".join(parts) for n in {minimum, min(minimum + 1, maximum)}
                for parts in product(_regex_samples(child), repeat=n)]
    if op in (_parser.ASSERT, _parser.ASSERT_NOT, _parser.AT):
        return [""]  # The compiled regex filters assertions after witness generation.
    raise AssertionError(f"Add witness generation for regex operation {op}")


def _regex_samples(parsed):
    return sorted({"".join(parts) for parts in product(*(_regex_piece(op, value) for op, value in parsed))})


def _pack_paths(rule):
    paths = [p for p in _regex_samples(_parser.parse(rule.pattern.pattern))
             if rule.match(p) and p not in rule.data.get("exclude", ())]
    assert paths, (rule.vendor, rule.data["id"])
    return paths


def _glob_paths(pattern):
    pieces = []
    for segment in pattern.split("/"):
        pieces.append(["", "sub", "sub/deep"] if segment == "**" else
                      [segment.replace("*", name).replace("?", "a") for name in ("", "demo")])
    return ["/".join(p for p in parts if p) for parts in product(*pieces)]


def _inventory(files):
    return {(i.path, h, i.scope, i.activation) for i in detect_instructions(files) for h in i.harnesses}


def _packs(files):
    out = set()
    for path, rule, _ in matches(files):
        if (rule.vendor, rule.data["id"]) in PACK_EXCEPTIONS:
            continue
        scope, activation = rule.data["scope"], rule.data["activation"]
        if rule.data.get("nested") and "/" in path:
            scope, activation = "path-specific", "path-scoped"
        out.add((path, rule.vendor, scope, activation))
    return out


@pytest.mark.parametrize("rule", [r for r in rules() if (r.vendor, r.data["id"]) not in PACK_EXCEPTIONS],
                         ids=lambda r: f"{r.vendor}/{r.data['id']}")
def test_pack_witnesses_have_identical_inventory_attribution(rule):
    for path in _pack_paths(rule):
        assert _inventory([path]) == _packs([path]), path


@pytest.mark.parametrize("rule", RULES, ids=lambda r: ",".join(r.globs) or "local-private")
def test_instruction_glob_witnesses_have_identical_pack_attribution(rule):
    paths = {p for g in rule.globs for p in _glob_paths(g)} if rule.globs else {"CLAUDE.local.md", "sub/CLAUDE.local.md"}
    assert any(rule.match(p) for p in paths)
    for path in paths:
        assert _inventory([path]) == _packs([path]), path
        assert any(match_posix_glob(g, path) for g in instruction_globs()) == any(
            r.match(path) and not r.local_private for r in RULES), path


@pytest.mark.parametrize("files", [
    ["AGENTS.md", "CLAUDE.md", "sub/AGENTS.md"],
    ["AGENTS.md", "CLAUDE.local.md", "sub/AGENTS.md"],
    ["AGENTS.md", ".claude/CLAUDE.md", "sub/AGENTS.md"],
    ["AGENTS.md", "sub/AGENTS.md", "sub/CLAUDE.md", "other/AGENTS.md"],
    ["AGENTS.md", ".junie/AGENTS.md", ".junie/playbook.md", ".junie/rules/a.md", ".junie/guidelines.md"],
    ["AGENTS.md", ".junie/playbook.md", ".junie/rules/a.md", ".junie/guidelines.md"],
    [".windsurf/global_rules.md", ".devin/global_rules.md", ".devin/rules/a.md", ".windsurf/rules/b.md"],
])
def test_contextual_fallbacks_keep_harness_scope_and_activation_in_step(files):
    assert _inventory(files) == _packs(files)


def test_exceptions_are_explicit_and_still_exist():
    assert PACK_EXCEPTIONS <= {(r.vendor, r.data["id"]) for r in rules()}
    assert {(r.vendor, r.data["id"]) for r in rules() if not r.data.get("recognized", True)} <= PACK_EXCEPTIONS
