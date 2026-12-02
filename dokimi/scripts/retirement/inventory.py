# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Index every edit the changed-lines mutator can make in the package and CLI."""

import argparse
import hashlib
import json
import subprocess
from dataclasses import asdict
from pathlib import Path

from scripts import mutate_changed as mc


def product_files():
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--", "dokimi/dokimi/*.py", "dokimi/cli.py"], cwd=mc.REPO,
    )
    return sorted(name.decode() for name in names.split(b"\0") if name)


def inventory():
    files = {}
    mutants = []
    for path in product_files():
        source = (mc.REPO / path).read_text(encoding="utf-8")
        edits = mc.mutants_for(path, source, set(range(1, source.count("\n") + 2)))
        files[path] = {"sha256": hashlib.sha256(source.encode()).hexdigest(), "breaks": len(edits)}
        for edit in edits:
            row = asdict(edit)
            for key in ("tests", "seconds", "waiver", "status"):
                del row[key]
            mutants.append(row)
    return {"files": files, "mutants": mutants}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = inventory()
    args.output.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    print(f"{len(data['files'])} product files, {len(data['mutants'])} breaks")


if __name__ == "__main__":
    main()
