# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Print proposed pack patches. Fetch only the URLs shipped in the reviewed packs."""

from __future__ import annotations

import difflib
import hashlib
import re
from copy import deepcopy
from datetime import date
from html.parser import HTMLParser
from typing import Any, Callable

import httpx
import yaml

from . import PACKS

HEADER = "# Copyright (C) 2026 Intel Corporation\n# SPDX-License-Identifier: Apache-2.0\n\n"


class _Text(HTMLParser):
    """Normalize visible text and keep paragraph boundaries in HTML documentation."""
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"p", "li", "tr", "div", "h1", "h2", "h3", "h4", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"}:
            self.hidden -= 1
        if tag in {"p", "li", "tr", "div", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def snapshot(raw: str, kind: str, selector: str) -> tuple[str, list[str]]:
    if kind == "html":
        parser = _Text()
        parser.feed(raw)
        raw = "".join(parser.parts)
    lines = [" ".join(line.split()) for line in raw.splitlines() if line.strip()]
    match = re.compile(selector, re.IGNORECASE)
    passages = list(dict.fromkeys(line for line in lines if match.search(line)))
    return hashlib.sha256("\n".join(lines).encode("utf-8", errors="surrogatepass")).hexdigest(), passages


def dump(data: dict[str, Any]) -> str:
    return HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)


def fetch(url: str) -> str:
    response = httpx.get(url, timeout=25, follow_redirects=True)
    response.raise_for_status()
    return response.content.decode("utf-8-sig")


def propose(vendor: str, pack: dict[str, Any], today: date, get: Callable[[str], str] = fetch
            ) -> tuple[str, list[str]]:
    """Return a git-applicable candidate and review notes; never write the installed pack."""
    candidate = deepcopy(pack)
    notes = []
    for key, source in candidate["sources"].items():
        digest, passages = snapshot(get(source["url"]), source["format"], source["selector"])
        passages = passages[:source.get("sample")]
        if not passages:
            removed = "\n".join("-" + line for line in source["passages"])
            raise ValueError(f"{source['url']}: section missing; review removed evidence\n{removed}")
        if source["sha256"] != digest:
            label = "changed section" if passages != source["passages"] else "changed outside selected passages"
            notes.append(f"{label}: {source['url']}")
        previous = source["passages"]
        source.update(sha256=digest, passages=passages)
        for rule in candidate["rules"]:
            if rule["source"] == key:
                _propose_rule(rule, previous, passages, today, notes)
    path = f"dokimi/dokimi/repos/vendor_rules/packs/{vendor}.yaml"
    before = (PACKS / f"{vendor}.yaml").read_text(encoding="utf-8")
    return "".join(difflib.unified_diff(before.splitlines(True), dump(candidate).splitlines(True),
                                        fromfile="a/" + path, tofile="b/" + path)), notes


def _propose_rule(rule: dict[str, Any], previous: list[str], passages: list[str], today: date, notes: list[str]) -> None:
    if not any(rule["quote"] in line for line in passages):
        old = next(line for line in previous if rule["quote"] in line)
        closest = difflib.get_close_matches(old, passages, n=1, cutoff=0.7)
        if not closest:
            diff = "\n".join(difflib.unified_diff(previous, passages, lineterm=""))
            raise ValueError(f"{rule['id']}: quote removed; review the section diff\n{diff}")
        words = closest[0].split()
        reference = rule["quote"].split()
        anchor = difflib.SequenceMatcher(None, reference, words).find_longest_match()
        start = max(0, anchor.b - anchor.a)
        rule["quote"] = " ".join(words[start:start + min(25, len(reference) + 4)])
        notes.append(f"{rule['id']}: review replacement quote and reconcile the rule before accepting")
    if table := rule.get("required_table"):
        new_keys = {}
        for passage in passages:
            if match := re.match(table, passage):
                new_keys[match[1]] = match[0]
        if not new_keys:
            raise ValueError(f"{rule['id']}: no required rows found; review the field table")
        rule["required_keys"] = new_keys
    if extract := rule.get("extract"):
        matches = set(re.findall(extract["pattern"], "\n".join(passages)))
        if len(matches) != 1:
            raise ValueError(f"{rule['id']}: expected one sourced value for {extract['field']}")
        rule[extract["field"]] = int(matches.pop()) * extract["multiplier"]
    rule["verified"] = today.isoformat()
