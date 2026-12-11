# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""The release gate list (.github/release-gate.yml), its verdict and the release-pr decisions (docs/releasing.md)."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest
import yaml

PROJECT = Path(__file__).resolve().parents[1]
ROOT = PROJECT.parent
sys.path.insert(0, str(PROJECT / "scripts"))


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, PROJECT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


gate = _load("check_release_gate")
rpr = _load("release_pr")
CONFIG = gate.load(gate.CONFIG)


def test_the_repository_gate_list_matches_the_workflows():
    """Every workflow is in the gate or excluded with a reason, and gate.yml calls each gate one in release mode."""
    assert gate.check(CONFIG) == []


@pytest.fixture
def workflows(tmp_path):
    copy = tmp_path / "workflows"
    shutil.copytree(gate.WORKFLOWS, copy)
    return copy


def test_a_new_workflow_that_is_not_listed_fails(workflows):
    (workflows / "new.yml").write_text("name: new\non: [push]\njobs: {}\n", encoding="utf-8")
    assert gate.check(CONFIG, workflows) == [
        "new.yml is not in .github/release-gate.yml: add it as `gate`, or with the reason the release does not need it"]


def test_a_gate_workflow_without_the_release_input_or_the_call_fails(workflows):
    path = workflows / "fuzz.yml"
    path.write_text(path.read_text(encoding="utf-8").replace("      release:\n        type: boolean\n", "", 1),
                    encoding="utf-8")
    assert "fuzz.yml has no boolean `release` input under on.workflow_call" in gate.check(CONFIG, workflows)
    gate_file = workflows / "gate.yml"
    data = yaml.safe_load(gate_file.read_text(encoding="utf-8"))
    data["jobs"]["codeql"]["with"]["release"] = False
    del data["jobs"]["conda-forge"]
    gate_file.write_text(yaml.safe_dump(data), encoding="utf-8")
    problems = gate.check(CONFIG, workflows)
    assert "gate.yml calls codeql.yml without `release: true`" in problems
    assert "conda-forge.yml is `gate` but gate.yml does not call it" in problems


def test_stale_entries_and_reasonless_exclusions_fail(workflows):
    config = json.loads(json.dumps(CONFIG))
    config["workflows"]["gone.yml"] = "was removed"
    config["workflows"]["mutation.yml"] = ""
    config["skipped_in_release"]["ci.yml"]["no-such-job"] = "x"
    config["required"].append("Tests (py3.99)")
    problems = gate.check(config, workflows)
    assert ".github/release-gate.yml lists gone.yml, which does not exist" in problems
    assert "mutation.yml: give `gate` or the reason it is left out" in problems
    assert "skipped_in_release names ci.yml job no-such-job, which does not exist" in problems


def test_a_required_name_must_match_a_gate_job():
    config = json.loads(json.dumps(CONFIG))
    config["required"].append("Tests (py3.99x)")
    assert gate.check(config) == []  # the template "Tests (py…)" matches any leg
    config["required"].append("Nothing like it")
    assert gate.check(config) == ["required job 'Nothing like it' matches no job of a gate workflow"]


def test_name_patterns_follow_how_github_names_jobs():
    assert gate.name_pattern("t", {"name": "Tests (py${{ matrix.python-version }})"}).match("Tests (py3.11)")
    assert gate.name_pattern("benchmark", {}).match("benchmark")
    assert gate.name_pattern("self", {}).match("self (1, a)")
    assert not gate.name_pattern("self", {}).match("selfish")


REAL_RUNS = json.loads((PROJECT / "tests" / "data" / "release_gate_run_jobs.json").read_text(encoding="utf-8"))["runs"]


def _passing_run() -> list[dict]:
    """A release run built from job names GitHub listed in real runs of each gate workflow, nested as release.yml
    calls gate.yml calls them, and cut at 100 characters as GitHub cuts a job name."""
    jobs = [{"name": "What this run does", "conclusion": "success"}, {"name": "gate / Last release", "conclusion": "success"}]
    for call, listed in REAL_RUNS.items():
        for job in listed:
            name = f"gate / {call} / {job['name'].removesuffix('...')}"
            jobs.append({"name": name if len(name) <= 100 else name[:97] + "...", "conclusion": job["conclusion"]})
    jobs.append({"name": "gate / Release gate verdict", "conclusion": None})
    return jobs


def test_the_real_names_cover_every_gate_job_and_required_leg():
    """The fixture is the evidence the verdict reads names as GitHub writes them: a matrix suffix, a cut name."""
    names = {j["name"] for j in _passing_run()}
    assert any(n.endswith("Tests (seed) (1)") for n in names) and any(n.endswith("...") for n in names)
    assert any(" / self / repo validate" in n for n in names)


def test_a_run_where_everything_passed_passes():
    assert gate.verdict(CONFIG, _passing_run()) == []


def test_a_failed_or_skipped_gate_job_fails_the_verdict():
    jobs = _passing_run()
    jobs.append({"name": "gate / ci / Tests (py3.12)", "conclusion": "failure"})
    assert "gate / ci / Tests (py3.12): failure" in gate.verdict(CONFIG, jobs)
    skipped = [dict(j, conclusion="skipped") if j["name"].endswith("Tests (latest deps, py3.13)") else j
               for j in _passing_run()]
    problems = gate.verdict(CONFIG, skipped)
    assert "required job 'Tests (latest deps, py3.13)' did not run" in problems
    assert any(p.endswith("skipped, not success") for p in problems)


def test_a_failed_required_job_is_named_once():
    """The first gate run on a fork listed each failed job twice, as failed and as a required job not passed."""
    jobs = [dict(j, conclusion="failure") if j["name"].endswith("Tests (py3.11)") else j for j in _passing_run()]
    problems = gate.verdict(CONFIG, jobs)
    assert len(problems) == 1 and problems[0].endswith("Tests (py3.11): failure")


def test_a_matrix_leg_that_never_ran_fails_the_verdict():
    jobs = [j for j in _passing_run() if not j["name"].endswith("Tests (py3.11)")]
    assert "required job 'Tests (py3.11)' did not run" in gate.verdict(CONFIG, jobs)


def test_jobs_outside_the_gate_do_not_decide_its_verdict():
    """release.yml's readiness shares the run; its failure is its own, reported by release.yml, not the gate's."""
    assert gate.verdict(CONFIG, _passing_run() + [{"name": "Release readiness", "conclusion": "failure"}]) == []


def test_a_skipped_in_release_job_may_skip():
    jobs = _passing_run() + [{"name": "gate / docs / Deploy to GitHub Pages", "conclusion": "skipped"},
                             {"name": "gate / ci / Mutation of changed lines", "conclusion": "skipped"}]
    assert gate.verdict(CONFIG, jobs) == []


def test_the_gate_check_runs_in_ci_and_the_verdict_in_gate_yml():
    ci = (gate.WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    assert "python scripts/check_release_gate.py check" in ci
    gate_yml = (gate.WORKFLOWS / "gate.yml").read_text(encoding="utf-8")
    assert "scripts/check_release_gate.py verdict" in gate_yml and gate.VERDICT_JOB in gate_yml


# release_pr.decide


def _state(**over):
    base = {"today": "2026-12-14", "event": "schedule", "interval_days": 14, "fragments": 5,
            "last_release": "2026-11-11T03:57:29Z", "last_skip": None, "open_prs": []}
    return {**base, **over}


def _pr(**over):
    base = {"number": 7, "title": "release: 0.3.0", "headRefName": "release/next", "labels": ["release"],
            "createdAt": "2026-12-14T07:30:00Z", "reviewDecision": "", "isOurs": True, "reminded": False,
            "missing_fragments": 0}
    return {**base, **over}


@pytest.mark.parametrize("state, action", [
    (_state(), "open"),
    (_state(last_release="2026-12-10T00:00:00Z"), "wait"),
    (_state(last_release="2026-11-30T00:00:00Z"), "open"),
    (_state(last_release="2026-11-01T00:00:00Z", last_skip="2026-12-07T00:00:00Z"), "wait"),
    (_state(fragments=0), "wait"),
    (_state(last_release="2026-12-13T00:00:00Z", event="workflow_dispatch"), "open"),
    (_state(last_release=None), "open"),
])
def test_when_a_release_pr_opens(state, action):
    assert rpr.decide(state)["action"] == action


def test_there_is_only_ever_one_release_pr():
    ours = _state(open_prs=[_pr(missing_fragments=2)])
    assert rpr.decide(ours)["action"] == "refresh"
    assert rpr.decide(_state(open_prs=[_pr()]))["action"] == "wait"   # holds every note: no daily force-push
    edited = _state(open_prs=[_pr(missing_fragments=2, edited=True)])
    assert rpr.decide(edited)["action"] == "nudge"   # a person trimmed the notes: never overwritten
    by_hand = _state(open_prs=[_pr(headRefName="someone:release-0.3.0", isOurs=False, labels=[])])
    assert rpr.decide(by_hand)["action"] == "wait"
    behind = _state(open_prs=[_pr(headRefName="x", isOurs=False, labels=[], missing_fragments=3)])
    assert rpr.decide(behind)["action"] == "nudge"
    two = _state(open_prs=[_pr(), _pr(number=8, headRefName="y", isOurs=False)])
    assert rpr.decide(two)["action"] == "wait" and "#7, #8" in rpr.decide(two)["why"]
    other = _state(open_prs=[_pr(title="fix: thing", headRefName="x", labels=[], isOurs=False)])
    assert rpr.decide(other)["action"] == "open"


def test_reminders_after_three_working_days_and_overdue_after_a_cycle():
    friday_open = _pr(createdAt="2026-12-11T07:30:00Z")
    assert "remind" not in rpr.decide(_state(today="2026-12-15", open_prs=[friday_open]))   # Mon, Tue: 2 days
    assert rpr.decide(_state(today="2026-12-16", open_prs=[friday_open]))["remind"] is True
    assert "remind" not in rpr.decide(_state(today="2026-12-16", open_prs=[dict(friday_open, reminded=True)]))
    assert "remind" not in rpr.decide(_state(today="2026-12-16", open_prs=[dict(friday_open, reviewDecision="APPROVED")]))
    assert rpr.decide(_state(today="2026-12-25", open_prs=[friday_open]))["overdue"] is True
    labelled = dict(friday_open, labels=["release", "release-overdue"])
    assert "overdue" not in rpr.decide(_state(today="2026-12-25", open_prs=[labelled]))


def test_the_pr_body_holds_counts_not_the_notes():
    summary = {"version": "0.3.0", "previous": "0.2.0", "bump": "9 Removed", "counts": {"Fixed": 535, "Removed": 9},
               "form": 3, "characters": 79_893, "budget": 100_000, "entries_without_lead_in": 61, "problems": []}
    text = rpr.body(summary, "https://example.test/gate")
    assert "| Fixed | 535 |" in text and "form 3 of 4, 79,893 of 100,000" in text and len(text) < 65_536
    assert "Problems" not in text
    assert "- late note" in rpr.body({**summary, "form": None, "problems": ["late note"]}, "")

