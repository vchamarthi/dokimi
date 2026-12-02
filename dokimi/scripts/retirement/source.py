# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Identify the specific product, tests, settings and tools measured in a checkout."""

import hashlib
import subprocess
from pathlib import Path


def inputs(root: Path) -> str:
    paths = subprocess.check_output([
        "git", "ls-files", "-cz", "--others", "--exclude-standard", "--",
        "dokimi", "ci", ".github", ":(exclude)dokimi/scripts/retirement/**",
    ], cwd=root).split(b"\0")
    signature = hashlib.sha256()
    for raw in sorted(filter(None, paths)):
        path = root / raw.decode()
        signature.update(raw + b"\0")
        if path.is_file():
            with path.open("rb") as stream:
                signature.update(hashlib.file_digest(stream, "sha256").digest())
        else:
            signature.update(b"missing")
    return signature.hexdigest()
