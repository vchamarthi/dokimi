# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Instruction files coding harnesses read, and the part of the tree each one applies to.

The table is what each harness documents, not what a given version does: ``repo reach``
measures that. Harnesses with the same scope and activation share a record, so ``AGENTS.md`` and
``CLAUDE.md`` at the root are two records, and a nested ``CLAUDE.md`` is path-scoped.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Any, Callable

LARGE_INSTRUCTION_BYTES = 200_000  # a file this big costs a session a large share of its context

AGENTS_MD = ("codex", "github-copilot", "cursor", "windsurf", "cline", "generic", "kiro")


@dataclass(frozen=True)  # mutation-ok[flip-bool]: nothing assigns to a Rule; frozen only guards the table against edits
class Rule:
    match: Callable[[str], bool]
    harnesses: tuple[str, ...]
    scope: str  # root | path-specific | mode-specific | local-private | legacy | capability | unknown
    activation: str  # always | path-scoped | mode-scoped | manual | on-demand | unknown
    directory: Callable[[str], str | None] = lambda p: None
    mode: Callable[[str], str | None] = lambda p: None
    legacy: bool = False
    local_private: bool = False
    nested: tuple[str, str] | None = None  # (scope, activation) when the file is below the root
    notes: tuple[str, ...] = ()
    globs: tuple[str, ...] = ()  # the files the rule matches, as manifest globs; none for a local-private rule
    unless: tuple[str, ...] = ()
    skill_reference: bool = False  # the file belongs to the skill whose SKILL.md is above it; its directory is that skill's


@dataclass
class Instruction:
    path: str
    harnesses: list[str]
    scope: str
    activation: str
    directory: str | None = None
    mode: str | None = None
    legacy: bool = False  # mutation-ok[flip-bool]: the one constructor, detect_instructions, passes legacy
    local_private: bool = False  # mutation-ok[flip-bool]: the one constructor, detect_instructions, passes local_private
    size_bytes: int | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "harnesses": self.harnesses, "scope": self.scope, "activation": self.activation,
                "directory": self.directory, "mode": self.mode, "legacy": self.legacy,
                "local_private": self.local_private, "size_bytes": self.size_bytes, "notes": self.notes}


def _named(name: str) -> Callable[[str], bool]:
    return lambda p: p == name


def _nested(name: str, but: tuple[str, ...] = ()) -> Callable[[str], bool]:
    return lambda p: p.endswith("/" + name) and p not in but


def _either(name: str) -> Callable[[str], bool]:
    return lambda p: p == name or p.endswith("/" + name)


def _under(prefix: str, pattern: str) -> Callable[[str], bool]:
    rx = re.compile(pattern)
    return lambda p: p.startswith(prefix) and rx.search(p[len(prefix):]) is not None


def _parent(p: str) -> str:
    return posixpath.dirname(p) or "."


def _ancestors(p: str) -> list[str]:
    """The directories above ``p``, the closest first."""
    out = []
    while "/" in p:
        p = p.rsplit("/", 1)[0]
        out.append(p)
    return out


def _nested_cursor_rule(p: str) -> bool:
    """A ``<dir>/.cursor/rules/*.mdc`` below the root; one under the root ``.cursor/rules/`` is the root rule's."""
    return not p.startswith(".cursor/rules/") and re.match(r"^.+/\.cursor/rules/.+\.mdc$", p) is not None


def _cursor_dir(p: str) -> str:
    """The directory a nested ``<dir>/.cursor/rules/*.mdc`` would apply to: ``<dir>``, the closest one."""
    return p.rsplit("/.cursor/rules/", 1)[0]


def _roo_mode(p: str) -> str:
    """The mode of a ``.roo/rules-<mode>/...`` or ``.roorules-<mode>`` file; only the rules that match one use it."""
    if p.startswith(".roo/rules-"):
        return p.split("/")[1].removeprefix("rules-")
    return re.sub(r"\.(md|txt)$", "", p.removeprefix(".roorules-"))


_SKILL_FILE = r"(?!(SKILL|CLAUDE\.local)\.md$)[^/]+\.md$"  # a Markdown file that is no SKILL.md (the skill rules match that) and no CLAUDE.local.md (local-private)
_SKILL_FILE_NOTES = ("a file of a skill other than its SKILL.md: read when SKILL.md sends the agent to it",)


def _claude_skill_file(p: str) -> bool:
    return re.match(r"^(?:.+/)?\.claude/skills/(.+/)?" + _SKILL_FILE, p) is not None


def _codex_skill_file(p: str) -> bool:
    return re.match(r"^(?:.+/)?\.(codex|agents)/skills/(.+/)?" + _SKILL_FILE, p) is not None


def is_skill_file(path: str) -> bool:
    """A ``*.md`` below a skills directory other than a ``SKILL.md``: a reference file of the skill, counted under it."""
    return _claude_skill_file(path) or _codex_skill_file(path)


def is_skill_reference(record: dict[str, Any]) -> bool:
    """An instruction record (as :meth:`Instruction.to_dict` gives it) made by a skill-reference rule for a file of a
    skill, not by another rule that matches the same path (an ``AGENTS.md`` below the skill keeps its own record)."""
    return bool(record["directory"]) and record["scope"] == "capability" and is_skill_file(record["path"])


RULES: tuple[Rule, ...] = (
    Rule(_named("AGENTS.md"), AGENTS_MD, "root", "always", globs=("AGENTS.md",)),
    Rule(_nested("AGENTS.md"), AGENTS_MD, "path-specific", "path-scoped", directory=_parent,
         globs=("*/**/AGENTS.md",)),
    Rule(_named("AGENTS.md"), ("junie",), "root", "always", globs=("AGENTS.md",),
         unless=(".junie/AGENTS.md",)),
    Rule(_either("AGENTS.md"), ("claude-code",), "root", "always", directory=_parent,
         nested=("path-specific", "path-scoped"), globs=("**/AGENTS.md",),
         unless=("CLAUDE.md", "CLAUDE.local.md", ".claude/CLAUDE.md")),
    Rule(_either("AGENTS.override.md"), ("codex",), "root", "always", directory=_parent,
         nested=("path-specific", "path-scoped"), globs=("**/AGENTS.override.md",)),
    Rule(_named("CLAUDE.md"), ("claude-code", "github-copilot"), "root", "always", globs=("CLAUDE.md",)),
    Rule(_named(".claude/CLAUDE.md"), ("claude-code", "github-copilot"), "root", "always", globs=(".claude/CLAUDE.md",)),
    Rule(_nested("CLAUDE.md", but=(".claude/CLAUDE.md",)), ("claude-code",), "path-specific", "path-scoped",
         directory=_parent, globs=("*/**/CLAUDE.md",)),
    Rule(_either("CLAUDE.local.md"), ("claude-code",), "local-private", "always", directory=_parent,
         local_private=True, notes=("personal file; a session of someone else does not see it",)),
    Rule(_under(".claude/rules/", r"\.md$"), ("claude-code",), "unknown", "unknown",
         notes=("activation depends on the rule's frontmatter",), globs=(".claude/rules/**/*.md",)),
    Rule(lambda p: re.fullmatch(r"(?:.+/)?\.claude/skills/(.+/)?SKILL\.md", p) is not None,
         ("claude-code",), "capability", "on-demand",
         directory=_parent, globs=("**/.claude/skills/**/SKILL.md",)),
    Rule(lambda p: re.match(r"^(?:.+/)?\.(codex|agents)/skills/(.+/)?SKILL\.md$", p) is not None, ("codex",),
         "capability", "on-demand", directory=_parent,
         globs=("**/.codex/skills/**/SKILL.md", "**/.agents/skills/**/SKILL.md")),
    Rule(_claude_skill_file, ("claude-code",), "capability", "on-demand", notes=_SKILL_FILE_NOTES,
         globs=("**/.claude/skills/**/?*.md",), skill_reference=True),
    Rule(_codex_skill_file, ("codex",), "capability", "on-demand", notes=_SKILL_FILE_NOTES,
         globs=("**/.codex/skills/**/?*.md", "**/.agents/skills/**/?*.md"), skill_reference=True),
    Rule(lambda p: re.fullmatch(r"\.(cline|clinerules|claude)/skills/[^/]+/SKILL\.md", p) is not None,
         ("cline",), "capability", "on-demand", directory=_parent,
         globs=(".cline/skills/*/SKILL.md", ".clinerules/skills/*/SKILL.md", ".claude/skills/*/SKILL.md")),
    Rule(lambda p: re.fullmatch(r"\.(cursor|agents)/skills/[^/]+/SKILL\.md", p) is not None,
         ("cursor",), "capability", "on-demand", directory=_parent,
         globs=(".cursor/skills/*/SKILL.md", ".agents/skills/*/SKILL.md")),
    Rule(lambda p: re.fullmatch(r"\.(gemini|agents)/skills/[^/]+/SKILL\.md", p) is not None,
         ("gemini",), "capability", "on-demand", directory=_parent,
         globs=(".gemini/skills/*/SKILL.md", ".agents/skills/*/SKILL.md")),
    Rule(lambda p: re.fullmatch(r"\.(github|claude|agents)/skills/[^/]+/SKILL\.md", p) is not None,
         ("github-copilot",), "capability", "on-demand", directory=_parent,
         globs=(".github/skills/*/SKILL.md", ".claude/skills/*/SKILL.md", ".agents/skills/*/SKILL.md")),
    Rule(lambda p: re.fullmatch(r"\.(kiro|agents)/skills/[^/]+/SKILL\.md", p) is not None,
         ("kiro",), "capability", "on-demand", directory=_parent,
         globs=(".kiro/skills/*/SKILL.md", ".agents/skills/*/SKILL.md")),
    Rule(lambda p: re.fullmatch(r"\.(devin|windsurf|agents)/skills/[^/]+/SKILL\.md", p) is not None,
         ("windsurf",), "capability", "on-demand", directory=_parent,
         globs=(".devin/skills/*/SKILL.md", ".windsurf/skills/*/SKILL.md", ".agents/skills/*/SKILL.md")),
    Rule(_under(".github/prompts/", r"\.prompt\.md$"), ("github-copilot",), "capability", "manual",
         globs=(".github/prompts/**/*.prompt.md",)),
    Rule(_named(".github/copilot-instructions.md"), ("github-copilot",), "root", "always",
         globs=(".github/copilot-instructions.md",)),
    Rule(_under(".github/instructions/", r"\.instructions\.md$"), ("github-copilot",), "path-specific",
         "path-scoped", notes=("the paths it applies to are in its applyTo frontmatter",),
         globs=(".github/instructions/**/*.instructions.md",)),
    Rule(_under(".github/agents/", r"\.agent\.md$"), ("github-copilot",), "capability", "manual",
         directory=_parent, globs=(".github/agents/**/*.agent.md",)),
    Rule(_under(".cursor/rules/", r"\.mdc$"), ("cursor",), "unknown", "unknown",
         notes=("activation depends on the rule's frontmatter",), globs=(".cursor/rules/**/*.mdc",)),
    # Cursor's rules docs (cursor.com/docs/context/rules, read 2026-10-23) place rules in the root
    # .cursor/rules only, and nested AGENTS.md: one below the root is listed, its scope not known.
    Rule(_nested_cursor_rule, ("cursor",), "unknown", "unknown", directory=_cursor_dir,
         notes=("below the root: Cursor documents only the root .cursor/rules, so whether it reads this "
                "one is not known",), globs=("*/**/.cursor/rules/?*.mdc", "*/**/.cursor/rules/*/**/*.mdc")),
    Rule(_named(".cursorrules"), ("cursor", "cline"), "legacy", "always", legacy=True, globs=(".cursorrules",)),
    Rule(_named("GEMINI.md"), ("gemini", "github-copilot"), "root", "always", globs=("GEMINI.md",)),
    Rule(_nested("GEMINI.md"), ("gemini",), "path-specific", "path-scoped", directory=_parent,
         globs=("*/**/GEMINI.md",)),
    Rule(lambda p: re.fullmatch(r"(?:.+/)?\.(devin|windsurf)/rules/.*\.md", p) is not None,
         ("windsurf",), "unknown", "unknown",
         globs=("**/.devin/rules/**/*.md", "**/.windsurf/rules/**/*.md")),
    Rule(_named(".devin/global_rules.md"), ("windsurf",), "root", "always",
         globs=(".devin/global_rules.md",)),
    Rule(_named(".windsurf/global_rules.md"), ("windsurf",), "root", "always",
         globs=(".windsurf/global_rules.md",), unless=(".devin/global_rules.md",)),
    Rule(_under(".kiro/steering/", r"\.md$"), ("kiro",), "unknown", "unknown",
         globs=(".kiro/steering/**/*.md",)),
    Rule(_under(".amazonq/rules/", r"\.md$"), ("amazon-q",), "root", "always",
         globs=(".amazonq/rules/**/*.md",)),
    Rule(_named(".junie/AGENTS.md"), ("junie",), "root", "always", globs=(".junie/AGENTS.md",)),
    Rule(_named(".junie/playbook.md"), ("junie",), "root", "always", globs=(".junie/playbook.md",),
         unless=(".junie/AGENTS.md",)),
    Rule(_under(".junie/rules/", r"^[^/]*\.md$"), ("junie",), "root", "always",
         globs=(".junie/rules/*.md",), unless=(".junie/AGENTS.md",)),
    Rule(lambda p: p == ".junie/guidelines.md" or re.fullmatch(r"\.junie/guidelines/.+\.md", p) is not None,
         ("junie",), "legacy", "always", globs=(".junie/guidelines.md", ".junie/guidelines/**/?*.md"),
         legacy=True, unless=(".junie/AGENTS.md", "AGENTS.md")),
    Rule(_named(".windsurfrules"), ("windsurf", "cline"), "legacy", "always", legacy=True,
         globs=(".windsurfrules",)),
    Rule(_under(".clinerules/", r"\.(md|txt)$"), ("cline",), "root", "unknown",
         globs=(".clinerules/**/*.md", ".clinerules/**/*.txt")),
    Rule(_under(".cline/rules/", r"\.(md|txt)$"), ("cline",), "root", "unknown",
         globs=(".cline/rules/**/*.md", ".cline/rules/**/*.txt")),
    Rule(_named(".clinerules"), ("cline",), "legacy", "always", legacy=True, globs=(".clinerules",)),
    Rule(_under(".roo/rules/", r"\.(md|txt)$"), ("roo-code",), "root", "always",
         globs=(".roo/rules/**/*.md", ".roo/rules/**/*.txt")),
    Rule(lambda p: re.match(r"^\.roo/rules-[^/]+/.+\.(md|txt)$", p) is not None, ("roo-code",), "mode-specific",
         "mode-scoped", directory=_parent, mode=_roo_mode,
         globs=(".roo/rules-?*/?*.md", ".roo/rules-?*/?*/**/*.md", ".roo/rules-?*/?*.txt",
                ".roo/rules-?*/?*/**/*.txt")),
    Rule(_named(".roorules"), ("roo-code",), "legacy", "always", legacy=True, globs=(".roorules",)),
    Rule(lambda p: re.match(r"^\.roorules-[^/]+$", p) is not None, ("roo-code",), "mode-specific", "mode-scoped",
         mode=_roo_mode, legacy=True, globs=(".roorules-?*",)),
    Rule(_named(".roomodes"), ("roo-code",), "mode-specific", "mode-scoped", globs=(".roomodes",)),
)


def instruction_globs() -> tuple[str, ...]:
    """The globs of every rule that is not local-private, in the order of :data:`RULES`, each once.

    Plain globs, no braces, so the 16-alternative cap on braces (contract §2) does not apply.
    ``tests/test_instruction_globs.py`` keeps them in step with the rules' predicates.
    """
    return tuple(dict.fromkeys(g for rule in RULES for g in rule.globs))


def detect_instructions(files: list[str], sizes: dict[str, int] | None = None) -> list[Instruction]:
    """Combine harnesses with the same scope and activation, sorted by path."""
    out: dict[tuple[str, str, str], Instruction] = {}
    paths = set(files)
    skills = {_parent(f) for f in files if posixpath.basename(f) == "SKILL.md" and any(r.match(f) for r in RULES)}
    for path in files:
        ancestors = ("", *(d + "/" for d in _ancestors(path)))
        for rule in RULES:
            if not rule.match(path) or any(parent + other in paths for parent in ancestors for other in rule.unless):
                continue
            nested = rule.nested is not None and "/" in path
            scope, activation = rule.nested if nested and rule.nested else (rule.scope, rule.activation)
            item = Instruction(path, list(rule.harnesses), scope, activation, directory=rule.directory(path),
                               mode=rule.mode(path), legacy=rule.legacy, local_private=rule.local_private,
                               notes=list(rule.notes))
            if rule.skill_reference:
                item.directory = next((d for d in _ancestors(path) if d in skills), None)
            size = (sizes or {}).get(path)
            if size is not None:
                item.size_bytes = size
                if size > LARGE_INSTRUCTION_BYTES:
                    item.notes.append(f"{size} bytes: loading it costs a large share of a session's context")
            key = (path, scope, activation)
            if key in out:
                out[key].harnesses.extend(h for h in item.harnesses if h not in out[key].harnesses)
            else:
                out[key] = item
    return sorted(out.values(), key=lambda i: (i.path, i.scope))
