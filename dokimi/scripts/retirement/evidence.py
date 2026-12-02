# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Read case-by-case line footprints and join complete mutation shards for retirement review."""

import hashlib
import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from scripts.retirement.matrix import passing
from scripts.retirement.selection import spare_set


def footprint_ids(directory):
    """A stable digest of the exact (source path, line set) pairs each case ran."""
    root = json.loads((directory / "baseline.json").read_text(encoding="utf-8"))["root"]
    with sqlite3.connect(directory / "footprints.sqlite") as db:
        contexts = dict(db.execute("select id, context from context"))
        files = db.execute("select id, path from file order by path").fetchall()
        digest = {}
        for fid, file in files:
            relative = Path(file).relative_to(root).as_posix()
            rows = db.execute("select context_id,numbits from line_bits where file_id=?", (fid,))
            for cid, bits in rows:
                name = contexts[cid]
                if name and bits and any(bits):
                    h = digest.setdefault(name, hashlib.sha256())
                    h.update(relative.encode() + b"\0" + len(bits).to_bytes(4, "big") + bits)
    return {name: h.hexdigest() for name, h in digest.items()}


def cases_and_costs(directory):
    cases = defaultdict(dict)
    protected = set()
    for path in sorted((directory / "phases").glob("*.jsonl")):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                name, phase, outcome, duration, keywords = json.loads(line)
                if {"outcome", "hypothesis", "hypothesis_explicit_examples"} & set(keywords):
                    protected.add(name)
                cases[name].setdefault(phase, (outcome, duration))
    seconds = {case: sum(duration for _, duration in phases.values())
               for case, phases in cases.items()}
    passed = {case for case, phases in cases.items() if passing({p: v[0] for p, v in phases.items()})}
    return passed, seconds, protected


def catches_from(shards, count, signature):
    """Reject missing or uncertain trials before choosing tests to drop."""
    completed = set()
    catches = defaultdict(set)
    for shard in shards:
        with sqlite3.connect(shard) as db:
            if db.execute("select signature from identity").fetchall() != [(signature,)]:
                raise ValueError("mutation shards use different inputs")
            for index, encoded in db.execute("select id,evidence from trials"):
                row = json.loads(encoded)
                if row["status"] != "complete" or index in completed or index != row["index"]:
                    raise ValueError(f"unresolved or duplicate mutation {index}")
                completed.add(index)
                for case in row["failed"]:
                    catches[case].add(index)
    if completed != set(range(count)):
        raise ValueError(f"need all {count} mutations, have {len(completed)}")
    return catches


def select(directory, shards, manifest, signature, reviewed, issue_linked):
    """Only cases explicitly reviewed for every never-remove category can enter the set."""
    if json.loads((directory / "baseline.json").read_text(encoding="utf-8"))["exit"]:
        raise ValueError("the unmodified suite must pass before proposing retirements")
    passed, seconds, protected = cases_and_costs(directory)
    paths = footprint_ids(directory)
    catches = catches_from(shards, len(manifest["mutants"]), signature)
    eligible = (set(reviewed) & passed & paths.keys()) - protected
    return spare_set(paths, catches, eligible, set(issue_linked), seconds)
