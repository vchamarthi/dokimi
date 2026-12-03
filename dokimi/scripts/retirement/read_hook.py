# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Observe product files opened as data, including in Python children."""

import atexit
import json
import os
import sys
from importlib.util import source_from_cache
from os import fsdecode, getcwd
from os.path import abspath, isabs, join, normpath
from pathlib import Path


def collection_owner(frame):
    source = provider = collection = False
    while frame is not None:
        code = frame.f_code
        file = code.co_filename.replace(os.sep, "/")
        source |= file.endswith("/hypothesis/internal/constants_ast.py") and code.co_name == "constants_from_module"
        provider |= file.endswith("/hypothesis/internal/conjecture/providers.py") and code.co_name == "_get_local_constants"
        collection |= file.endswith("/_hypothesis_pytestplugin.py") and code.co_name == "pytest_collection_modifyitems"
        frame = frame.f_back
    return "@hypothesis" if source and provider and collection else "@unknown"


def source_path(filename):
    file = fsdecode(filename)
    if not file.endswith((".py", ".pyc")):
        return None
    try:
        file = normpath(file if isabs(file) else join(getcwd(), file))
    except FileNotFoundError:
        return None
    if file.endswith(".pyc"):
        try:
            return source_from_cache(file)
        except ValueError:
            return file[:-1]
    return file


class SourceReads:
    def __init__(self, root, output):
        self.root = abspath(root)
        self.package = join(self.root, "dokimi", "dokimi", "")
        self.cli = join(self.root, "dokimi", "cli.py")
        self.seen = set()
        self.output = Path(output)
        self.getenv = os.environ.get

    def observe(self, event, args):
        if event != "open" or not isinstance(args[0], (str, bytes)):
            return
        if len(args) > 2 and isinstance(args[2], int) and args[2] & os.O_ACCMODE == os.O_WRONLY:
            return
        file = source_path(args[0])
        if not file or (file != self.cli and not file.startswith(self.package)):
            return
        try:
            caller = sys._getframe(1)
        except ValueError:
            return
        if (caller.f_code.co_filename == "<frozen importlib._bootstrap_external>" and caller.f_code.co_name == "get_data"
                and caller.f_back and caller.f_back.f_code.co_filename == caller.f_code.co_filename
                and caller.f_back.f_code.co_name == "get_code"):
            return
        owner = self.getenv("PYTEST_CURRENT_TEST", "").rsplit(" (", 1)[0] or collection_owner(caller)
        self.seen.add((owner, file[len(self.root) + 1:].replace(os.sep, "/")))

    def save(self):
        destination = self.output / f"{os.getpid()}.json"
        destination.write_text(json.dumps(sorted(self.seen)), encoding="utf-8")


def install(root, output):
    audit = SourceReads(root, output)
    if hasattr(os, "register_at_fork"):
        os.register_at_fork(after_in_child=audit.seen.clear)
    atexit.register(audit.save)
    sys.addaudithook(audit.observe)
