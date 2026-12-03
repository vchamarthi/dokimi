# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Read case-by-case line footprints and join complete mutation shards for retirement review."""

import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from scripts.retirement.matrix import passing, signature
from scripts.retirement.readers import phase_outcomes
from scripts.retirement.selection import spare_set


def footprint_ids(directory):
    """A stable digest of the exact (source path, line set) pairs each case ran."""
    root = json.loads((directory / "baseline.json").read_text(encoding="utf-8"))["root"]
    with closing(sqlite3.connect(directory / "footprints.sqlite")) as db:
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
        with closing(sqlite3.connect(shard)) as db:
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


def check_baseline(directory, known_failures):
    """Permit an explicitly reviewed set of failed case/phase pairs only on an ordinary test failure."""
    status = json.loads((directory / "baseline.json").read_text(encoding="utf-8"))["exit"]
    if not known_failures and not status:
        return
    states, _ = phase_outcomes(directory / "phases")
    failures = {key for key, outcome in states.items() if outcome == "failed"}
    if status != 1 or not known_failures or failures != set(known_failures):
        raise ValueError("unmodified suite differs from its approved failure list")


def select(directory, shards, manifest, signature, reviewed, issue_linked, known_failures=()):
    """Only cases explicitly reviewed for every never-remove category can enter the set."""
    check_baseline(directory, known_failures)
    passed, seconds, protected = cases_and_costs(directory)
    paths = {case: footprint for case, footprint in footprint_ids(directory).items() if case in passed}
    count = sum(file["breaks"] for file in manifest["files"].values())
    if count != len(manifest["mutants"]):
        raise ValueError("mutation inventory is incomplete")
    catches = catches_from(shards, count, signature)
    eligible = (set(reviewed) & passed & paths.keys()) - protected
    return spare_set(paths, catches, eligible, set(issue_linked), seconds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("review", type=Path, help="JSON with reviewed eligible node IDs and issue_linked IDs")
    parser.add_argument("shards", type=Path, nargs="+")
    parser.add_argument("--full-suite", action="store_true")
    parser.add_argument("--known-failures", type=Path,
                        help="reviewed JSON pairs [pytest node ID, phase] expected on the unmodified suite")
    args = parser.parse_args()
    review = json.loads(args.review.read_text(encoding="utf-8"))
    manifest = json.loads(args.inventory.read_text(encoding="utf-8"))
    key = signature(args) + ("-full" if args.full_suite else "-cover")
    known = ([tuple(pair) for pair in json.loads(args.known_failures.read_text(encoding="utf-8"))]
             if args.known_failures else [])
    witnesses = select(args.baseline, args.shards, manifest, key,
                       review["eligible"], review["issue_linked"], known)
    print(json.dumps(witnesses, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
