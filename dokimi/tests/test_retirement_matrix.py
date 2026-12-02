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
