# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Run the footprint selection again to identify cases that read product source as data.

From the package checkout, use the same pytest selection and seed as for footprints::

    python -m scripts.retirement.readers /tmp/baseline -n 3 --randomly-seed=8171

Both runs must have identical case and phase outcomes. The resulting source reader
index is consumed automatically when running the mutation matrix against that baseline.
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

from scripts.retirement.matrix import baseline_cases
from scripts.retirement.source import inputs


def phase_outcomes(directory):
    states = {}
    properties = set()
    for path in directory.glob("*.jsonl"):
        with path.open(encoding="utf-8") as stream:
            for line in stream:
                name, phase, result, _, markers = json.loads(line)
                key = name, phase
                if states.setdefault(key, result) != result:
                    raise ValueError(f"Different outcomes for {name} during {phase}")
                if {"hypothesis", "is_hypothesis_test"} & set(markers):
                    properties.add(name)
    return states, properties


def source_index(observations, passing, properties, collected):
    readers = defaultdict(set)
    unknown = set()
    for owner, file in observations:
        if owner == "@hypothesis":
            readers[file].update(properties & passing)
        elif owner.startswith("@"):
            unknown.add(file)
        elif owner in passing:
            readers[file].add(owner)
        elif owner not in collected:
            unknown.add(file)
    return {"reads": {p: sorted(ns) for p, ns in sorted(readers.items())}, "unassigned_paths": sorted(unknown)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    root = Path(__file__).resolve().parents[3]
    metadata = json.loads((baseline / "baseline.json").read_text(encoding="utf-8"))
    if inputs(root) != metadata["input"] or metadata["python"] != sys.version:
        raise ValueError("Source readers need the same checkout inputs and Python as the footprint run")
    states, properties = phase_outcomes(baseline / "phases")
    passing = baseline_cases(baseline / "phases")
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        reports, opens = scratch / "phases", scratch / "opens"
        reports.mkdir()
        opens.mkdir()
        hook = "import os\nfrom retirement.read_hook import install\ninstall(os.environ['RETIRE_ROOT'], os.environ['RETIRE_OPENS'])\n"
        (scratch / "sitecustomize.py").write_text(hook, encoding="utf-8")
        env = {**os.environ, "RETIRE_ROOT": str(root), "RETIRE_OPENS": str(opens),
               "RETIRE_REPORTS": str(reports), "RETIRE_READERS_ONLY": "1",
               "PYTHONPATH": os.pathsep.join([temporary, str(root / "dokimi/scripts"), os.environ.get("PYTHONPATH", "")])}
        result = subprocess.run([sys.executable, "-m", "pytest", "-p", "retirement.trace", *args.pytest_args],
                                cwd=root / "dokimi", env=env, check=False)
        observed, current_properties = phase_outcomes(reports)
        if (not states or result.returncode != metadata["exit"] or observed != states
                or current_properties != properties or not any(opens.glob("*.json"))):
            raise ValueError("Source-reader controls differ from the footprint baseline")
        observations = (pair for log in opens.glob("*.json") for pair in json.loads(log.read_text(encoding="utf-8")))
        index = source_index(observations, passing, properties, {name for name, _ in states})
    index.update(input=metadata["input"], python=sys.version)
    target = baseline / "source-readers.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=baseline, delete=False, encoding="utf-8") as output:
        json.dump(index, output, sort_keys=True)
    Path(output.name).replace(target)


if __name__ == "__main__":
    main()
