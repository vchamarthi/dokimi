# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The retirement matrix preserves individual witnesses across a proposed batch."""

import json

import pytest

from scripts.retirement.matrix import cases_for, checkpoint, classify, recover
from scripts.retirement.selection import spare_set

PASS = dict.fromkeys(("setup", "call", "teardown"), "passed")


def test_two_witnesses_of_one_break_are_both_recorded():
    failed = dict(PASS, call="failed")
    reports = {"a": failed, "b": failed, "c": PASS}
    assert classify(1, reports, set(reports)) == ("complete", ["a", "b"], 0)
    assert classify(1, reports, {*reports, "absent"}) == ("inconclusive", ["a", "b"], 1)
    assert classify(2, {}, {"absent"}) == ("inconclusive", [], 1)


def test_unknown_owner_widens_the_run():
    edit = {"line": 4, "start": [4, 0], "end": [5, 4]}
    passed = {"first", "second", "third"}
    assert cases_for(edit, {4: ["first"], 5: ["second"]}, passed) == {"first", "second"}
    assert cases_for(edit, {4: [""], 5: ["second"]}, passed) == passed
    assert cases_for(edit, {}, passed) == passed


def test_recovery_uses_only_whole_rows_from_the_same_run(tmp_path):
    log = tmp_path / "log"
    row = json.dumps({"index": 1, "failed": ["example"]})
    log.write_text(f'RETIRE_ROW old {row}\nRETIRE_ROW key {row}\nRETIRE_ROW key {{"index":2', encoding="utf-8")
    path = tmp_path / "checkpoint"
    db = checkpoint(path, "key")
    recover(db, "key", log)
    recover(db, "key", log)
    assert list(db.execute("SELECT id, evidence FROM trials")) == [(1, row)]
    db.close()
    with pytest.raises(ValueError, match="checkpoint belongs to different"):
        checkpoint(path, "other")


def test_mutual_duplicates_keep_issue_then_speed_and_never_drop_unique_evidence():
    paths = dict.fromkeys(("issue", "fast", "slow", "unique", "protected", "weak"), "same")
    catches = {"issue": {1}, "fast": {1}, "slow": {1}, "unique": {2}, "protected": {3}, "weak": set()}
    times = {"issue": 20, "fast": 1, "slow": 5, "unique": 2, "protected": 3, "weak": 1}
    reviewed = set(paths) - {"protected"}
    assert spare_set(paths, catches, reviewed, {"issue"}, times) == {"slow": "issue", "fast": "issue"}
    assert spare_set(paths, catches, reviewed, set(), times) == {"issue": "fast", "slow": "fast"}


def test_source_readers_include_direct_reads_and_collection_time_inputs(tmp_path):
    from scripts.retirement.matrix import reader_cases
    from scripts.retirement.readers import source_index

    regular = "tests/test_guard.py::test_guard"
    property_case = "tests/test_property.py::test_property"
    passed = {regular, property_case}
    opens = [(regular, "direct.py"), ("@hypothesis", "constants.py"),
             ("@file:tests/test_guard.py", "collection.py"), ("@unknown", "unknown.py"),
             ("uncollected::nested", "child.py"), ("baseline-failure", "held.py")]
    index = source_index(opens, passed, {property_case}, passed | {"baseline-failure"})
    metadata = {"input": "source", "python": "interpreter"}
    path = tmp_path / "source-readers.json"
    path.write_text(json.dumps({**index, **metadata}), encoding="utf-8")
    readers, unknown = reader_cases(tmp_path, metadata, passed)
    assert readers == {"direct.py": {regular}, "constants.py": {property_case}}
    assert unknown == {"unknown.py", "child.py", "collection.py"}
    with pytest.raises(ValueError, match="outside the passing baseline"):
        reader_cases(tmp_path, metadata, {regular})


def test_only_the_approved_baseline_failures_are_accepted(tmp_path):
    from scripts.retirement.evidence import check_baseline

    node = "tests/test_example.py::test_known"
    phases = tmp_path / "phases"
    phases.mkdir()
    (phases / "worker.jsonl").write_text(json.dumps([node, "call", "failed", 0, []]) + "\n", encoding="utf-8")
    meta = tmp_path / "baseline.json"
    meta.write_text('{"exit": 1}', encoding="utf-8")
    check_baseline(tmp_path, {(node, "call")})
    for approved in (set(), {(node, "setup")}, {(node, "call"), ("unseen", "call")}):
        with pytest.raises(ValueError, match="approved failure list"):
            check_baseline(tmp_path, approved)
    meta.write_text('{"exit": 2}', encoding="utf-8")
    with pytest.raises(ValueError, match="approved failure list"):
        check_baseline(tmp_path, {(node, "call")})


def test_only_hypothesis_collection_of_module_constants_uses_the_property_cases():
    from types import SimpleNamespace

    from scripts.retirement.read_hook import collection_owner

    def frame(file, function, parent=None):
        code = SimpleNamespace(co_filename="/site-packages/" + file, co_name=function)
        return SimpleNamespace(f_code=code, f_back=parent)

    hook = frame("_hypothesis_pytestplugin.py", "pytest_collection_modifyitems")
    provider = frame("hypothesis/internal/conjecture/providers.py", "_get_local_constants", hook)
    source = "hypothesis/internal/constants_ast.py"
    assert collection_owner(frame(source, "constants_from_module", provider)) == "@hypothesis"
    assert collection_owner(frame(source, "constants_from_module", hook)) == "@unknown"
    assert collection_owner(provider) == "@unknown"
