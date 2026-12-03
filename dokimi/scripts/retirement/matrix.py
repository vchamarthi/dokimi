# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Record which passing tests detect each of the product's single-source mutations.

From the project directory, with the same Python and locked dependencies throughout::

    python -m scripts.retirement.inventory /tmp/inventory.json
    python scripts/retirement/footprints.py /tmp/baseline -n 3 --randomly-seed=8171
    python -m scripts.retirement.readers /tmp/baseline -n 3 --randomly-seed=8171
    python -m scripts.retirement.matrix /tmp/inventory.json /tmp/baseline /tmp/matrix.sqlite --workers 3

Commit the test and product inputs before starting. Each worker checks its private clone
against the measured source. The default runs the cases observed on the affected lines,
widening to all passing cases on missing or unattributed coverage. With the reader
index it also runs tests that opened the changed file as data. Use --full-suite to
also exercise readers outside the measured line contexts on each edit. Python children
that clear PYTHONPATH or bypass site initialization can fall outside the footprint.

Rerun with the same database to resume. Each finished row is also streamed for recovery
with --resume-log when a disposable runner loses its database. Use a separate checkpoint
per shard. Inconclusive rows can be retried with a different timeout.
"""

import argparse
import copy
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import coverage

from scripts import mutate_changed as mc
from scripts.retirement.source import inputs

SEED = "8171"
PLUGIN = Path(__file__).parent.resolve()
OUTPUT_LOCK = threading.Lock()


def passing(phases):
    return all(phases.get(phase) == "passed" for phase in ("setup", "call", "teardown"))


def baseline_cases(directory):
    cases = defaultdict(dict)
    for file in sorted(directory.glob("*.jsonl")):
        with file.open(encoding="utf-8") as stream:
            for line in stream:
                node, phase, outcome, _, _ = json.loads(line)
                old = cases[node].setdefault(phase, outcome)
                if old != outcome:
                    raise ValueError(f"conflicting baseline for {node}")
    if not cases:
        raise ValueError("missing baseline results")
    return {node for node, phases in cases.items() if passing(phases)}


def cases_for(edit, contexts, passed):
    # Include every spanned line of a multiline expression. Collection has no individual owner.
    seen = set()
    for line in range(min(edit["line"], edit["start"][0]), edit["end"][0] + 1):
        seen.update(contexts.get(line, ()))
    if not seen or "" in seen:
        return passed
    return seen & passed


def classify(code, observed, expected):
    failed = {case for case in expected if "failed" in observed.get(case, {}).values()}
    missing = {case for case in expected if not passing(observed.get(case, {}))} - failed
    if code not in (0, 1) or missing or (code == 1) != bool(failed):
        return "inconclusive", sorted(failed), len(missing)
    return "complete", sorted(failed), 0


def measure(project, scratch, cases, timeout):
    selected = scratch / "cases.json"
    selected.write_text(json.dumps(sorted(cases)), encoding="utf-8")
    output = scratch / "observed.json"
    output.unlink(missing_ok=True)
    env = {"RETIRE_OBSERVATIONS": str(output), "RETIRE_SELECTED": str(selected),
           "PYTHONPATH": os.pathsep.join([str(PLUGIN), os.environ.get("PYTHONPATH", "")])}
    files = sorted({node.split("::", 1)[0] for node in cases})
    args = ["-p", "observations", "--randomly-seed", SEED, "--tb=no", "--maxfail=0", *files]
    code, log = mc._pytest(project, args, timeout, env)
    observed = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
    status, failed, missing = classify(code, observed, cases)
    return {"status": status, "failed": failed, "missing": missing, "exit": code,
            "detail": log[-1200:] if status != "complete" else ""}


def trial(work, scratch, row, cases, timeout):
    edit = mc.Mutant(**row)
    target = work / edit.path
    original = target.read_text(encoding="utf-8")
    try:
        mc._write_source(target, mc.apply(original, edit))
        answer = measure(work / "dokimi", scratch, cases, timeout)
    finally:
        mc._write_source(target, original)
    if answer["failed"]:
        control = measure(work / "dokimi", scratch, set(answer["failed"]), timeout)
        if control["status"] != "complete" or control["failed"]:
            answer["status"] = "inconclusive"
            answer["control"] = control
    return answer


def checkpoint(path, signature):
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS identity (signature TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS trials (id INTEGER PRIMARY KEY, evidence TEXT NOT NULL)")
            old = db.execute("SELECT signature FROM identity").fetchall()
            if old and old != [(signature,)]:
                raise ValueError("checkpoint belongs to different code, tests, interpreter or coverage")
            db.execute("INSERT OR IGNORE INTO identity VALUES (?)", (signature,))
    except (sqlite3.Error, ValueError):
        db.close()
        raise
    return db


def signature(args):
    sha = hashlib.sha256()
    readers = args.baseline / "source-readers.json"
    if readers.is_file():
        sha.update(hashlib.sha256(readers.read_bytes()).digest())
    for path in [args.inventory, args.baseline / "footprints.sqlite", args.baseline / "baseline.json",
                 *sorted((args.baseline / "phases").glob("*.jsonl")),
                 *sorted(PLUGIN.glob("*.py")), Path(mc.__file__)]:
        with path.open("rb") as stream:
            sha.update(hashlib.file_digest(stream, "sha256").digest())
    sha.update(sys.version.encode())
    sha.update(subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=mc.REPO))
    return sha.hexdigest()


def ordered_edits(edits, shard, shards):
    # Keep a module together for coverage queries. Start with a mix of modules across the shards.
    groups = defaultdict(list)
    for index, row in enumerate(edits):
        groups[row["path"]].append((index, row))
    paths = sorted(groups, key=lambda p: hashlib.sha256(p.encode()).digest())
    offset = len(paths) * shard // shards
    for path in paths[offset:] + paths[:offset]:
        yield from groups[path]


def reader_cases(directory, metadata, passed):
    path = directory / "source-readers.json"
    if not path.exists():
        return {}, set()
    index = json.loads(path.read_text(encoding="utf-8"))
    if index["input"] != metadata["input"] or index["python"] != metadata["python"]:
        raise ValueError("Source reader inputs or Python differ from the baseline")
    readers = {file: set(cases) for file, cases in index["reads"].items()}
    if any(not cases <= passed for cases in readers.values()):
        raise ValueError("Source reader index contains cases outside the passing baseline")
    return readers, set(index["unassigned_paths"])


def scan(args, db, key, work, scratch):
    manifest = json.loads(args.inventory.read_text(encoding="utf-8"))
    passed = baseline_cases(args.baseline / "phases")
    data = coverage.CoverageData(basename=str(args.baseline / "footprints.sqlite"))
    data.read()
    metadata = json.loads((args.baseline / "baseline.json").read_text(encoding="utf-8"))
    if metadata["input"] != inputs(work) or metadata["python"] != sys.version:
        raise ValueError("baseline inputs or interpreter differ from the private clone")
    original_root = Path(metadata["root"])
    readers, unassigned = reader_cases(args.baseline, metadata, passed)
    measured = set(data.measured_files())
    if not any(str(original_root / path) in measured for path in manifest["files"]):
        raise ValueError("coverage does not match the specified source root")
    done = {index for index, evidence in db.execute("SELECT id, evidence FROM trials")
            if not args.retry_inconclusive or json.loads(evidence)["status"] == "complete"}
    last = None
    started = time.monotonic()
    for index, row in ordered_edits(manifest["mutants"], args.shard, args.shards):
        if index in done or index % args.shards != args.shard:
            continue
        path = row["path"]
        if path != last:
            if hashlib.sha256((work / path).read_bytes()).hexdigest() != manifest["files"][path]["sha256"]:
                raise ValueError(f"indexed edits belong to a different version of {path}")
            contexts = data.contexts_by_lineno(str(original_root / path))
            last = path
        cases = passed if args.full_suite or path in unassigned else (cases_for(row, contexts, passed) or passed)
        if cases is not passed:
            cases = cases | readers.get(path, set())
        begin = time.monotonic()
        result = trial(work, scratch, row, cases or passed, args.timeout)
        result.update(index=index, seconds=round(time.monotonic() - begin, 3), selected=len(cases or passed))
        encoded = json.dumps(result, separators=(",", ":"))
        with db:
            db.execute("INSERT OR REPLACE INTO trials VALUES (?,?)", (index, encoded))
        with OUTPUT_LOCK:
            print(f"RETIRE_ROW {key} {encoded}", flush=True)
        if args.seconds and time.monotonic() - started >= args.seconds:
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--shards", type=int, default=1)
    parser.add_argument("--workers", type=int, default=1, help="independent private clones inside this shard")
    parser.add_argument("--seconds", type=float, help="finish the current row then checkpoint")
    parser.add_argument("--timeout", type=float, default=1800)
    parser.add_argument("--full-suite", action="store_true", help="run every passing baseline case for each break")
    parser.add_argument("--retry-inconclusive", action="store_true", help="repeat unresolved trials when resuming")
    parser.add_argument("--resume-log", type=Path, help="recover rows streamed before a launcher interruption")
    args = parser.parse_args()
    if not 0 <= args.shard < args.shards:
        parser.error("--shard is zero-based and must be less than --shards")
    if args.workers < 1:
        parser.error("--workers must be positive")
    key = signature(args) + ("-full" if args.full_suite else "-cover")
    with closing(checkpoint(args.checkpoint, key)) as db:
        if args.resume_log:
            recover(db, key, args.resume_log)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(worker, args, key, n) for n in range(args.workers)]
        for job in jobs:
            job.result()


def clone_workspace(work):
    subprocess.run(["git", "clone", "-q", "--local", str(mc.REPO), str(work)], check=True)
    subprocess.run(["git", "checkout", "-q", "--detach", "HEAD"], cwd=work, check=True)
    venv = mc.REPO / ".venv"
    if venv.exists():
        (work / ".venv").symlink_to(venv.resolve(), target_is_directory=True)
    upstream = subprocess.run(["git", "rev-parse", "--verify", "refs/remotes/origin/main"],
                              cwd=mc.REPO, capture_output=True, text=True, check=False)
    if upstream.returncode == 0:
        subprocess.run(["git", "update-ref", "refs/remotes/origin/main", upstream.stdout.strip()],
                       cwd=work, check=True)


def worker(args, key, number):
    args = copy.copy(args)
    args.shard += number * args.shards
    args.shards *= args.workers
    with closing(sqlite3.connect(args.checkpoint)) as db, tempfile.TemporaryDirectory(prefix="retire-trial-") as tmp:
        work = Path(tmp) / "source"
        clone_workspace(work)
        scan(args, db, key, work, Path(tmp))


def recover(db, key, log):
    prefix = f"RETIRE_ROW {key} "
    with log.open(encoding="utf-8") as lines, db:
        for line in lines:
            if line.startswith(prefix) and line.endswith("\n"):
                encoded = line[len(prefix):].rstrip("\n")
                index = json.loads(encoded)["index"]
                db.execute("INSERT OR IGNORE INTO trials VALUES (?,?)", (index, encoded))


if __name__ == "__main__":
    main()
