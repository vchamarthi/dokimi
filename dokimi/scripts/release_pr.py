#!/usr/bin/env python
# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""What the release-pr workflow does today, and the text it writes. Standard library only.

    python scripts/release_pr.py decide --state state.json    # prints one action as JSON
    python scripts/release_pr.py body --summary summary.json --gate-url URL

``decide`` takes the repository's state (open release PRs, the last release, skipped cycles, the
fragments waiting) and returns one of: ``open`` a release PR, ``refresh`` ours, ``nudge`` a release
PR someone opened by hand, or ``wait``. It never merges: a person approves and merges the release PR.

A release PR is one on the bot branch ``release/next``, one titled ``release: ...`` or one labelled
``release``, whoever opened it. There is only ever one: while one is open, no other is opened, and a
PR opened by hand, or ours once a person has pushed to it (an edit of the notes), is never pushed to, only
told when main has notes it does not hold. Ours is rebuilt only when main has notes it lacks.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

BRANCH = "release/next"
LABEL = "release"
SKIP_LABEL = "skip-release"
OVERDUE_LABEL = "release-overdue"
INTERVAL_DAYS = 14
REMIND_AFTER_WORKING_DAYS = 3
MARKER = "<!-- release-pr -->"


def is_release_pr(pr: dict[str, Any]) -> bool:
    return (pr.get("headRefName") == BRANCH or str(pr.get("title", "")).lower().startswith("release:")
            or LABEL in pr.get("labels", []))


def working_days(start: date, end: date) -> int:
    """Weekdays after ``start`` up to and including ``end``."""
    days, day = 0, start
    while day < end:
        day += timedelta(days=1)
        days += day.weekday() < 5
    return days


def _open_pr_action(pr: dict[str, Any], today: date, interval: int) -> dict[str, Any]:
    """What to do with the one open release PR: rebuild ours, nudge or leave one opened by hand; remind; mark overdue."""
    opened = date.fromisoformat(pr["createdAt"][:10])
    steps: dict[str, Any] = {"number": pr["number"]}
    if (working_days(opened, today) >= REMIND_AFTER_WORKING_DAYS and not pr.get("reminded")
            and pr.get("reviewDecision") != "APPROVED"):
        steps["remind"] = True
    if (today - opened).days >= interval and OVERDUE_LABEL not in pr.get("labels", []):
        steps["overdue"] = True
    if pr.get("isOurs") and pr.get("missing_fragments") and not pr.get("edited"):
        return {"action": "refresh", **steps, "why": f"#{pr['number']} lacks {pr['missing_fragments']} notes main has: "
                "rebuild it from main"}
    if pr.get("isOurs") and not pr.get("missing_fragments"):
        return {"action": "wait", **steps, "why": f"#{pr['number']} holds every note on main"}
    if pr.get("missing_fragments"):   # opened by hand, or ours with a person's commits on it: never overwritten
        return {"action": "nudge", **steps, "why": f"#{pr['number']} was opened by hand and main has "
                f"{pr['missing_fragments']} notes it does not hold"}
    return {"action": "wait", **steps, "why": f"#{pr['number']}, opened by hand, is current"}


def _due_action(state: dict[str, Any], today: date, interval: int) -> dict[str, Any]:
    """With no release PR open: open one when notes wait and a cycle has passed (or a person asked)."""
    if not state.get("fragments"):
        return {"action": "wait", "why": "no changelog note is waiting: nothing to release"}
    if state.get("event") == "workflow_dispatch":
        return {"action": "open", "why": "started by hand"}
    since = max((d for d in (state.get("last_release"), state.get("last_skip")) if d), default=None)
    if since is None:
        return {"action": "open", "why": "no release yet"}
    due = date.fromisoformat(since[:10]) + timedelta(days=interval)
    if today < due:
        return {"action": "wait", "why": f"the next release is due {due.isoformat()} ({interval} days after {since[:10]})"}
    return {"action": "open", "why": f"due since {due.isoformat()}"}


def decide(state: dict[str, Any]) -> dict[str, Any]:
    """One action for today. ``state``: ``today``, ``event`` (schedule or workflow_dispatch),
    ``interval_days``, ``fragments`` (entries waiting on main), ``last_release`` (ISO date or None),
    ``last_skip`` (when a release PR was last closed with ``skip-release``, or None), ``open_prs``
    (number, title, headRefName, labels, createdAt, reviewDecision, isOurs, edited, reminded,
    missing_fragments)."""
    today = date.fromisoformat(state["today"])
    interval = int(state.get("interval_days") or INTERVAL_DAYS)
    prs = [pr for pr in state.get("open_prs", []) if is_release_pr(pr)]
    if len(prs) > 1:
        return {"action": "wait", "why": "more than one release PR is open: "
                + ", ".join(f"#{pr['number']}" for pr in prs) + "; close all but one"}
    return _open_pr_action(prs[0], today, interval) if prs else _due_action(state, today, interval)


def body(summary: dict[str, Any], gate_url: str) -> str:
    """The release PR description: never the notes themselves (a PR body holds 65,536 characters)."""
    counts = summary.get("counts", {})
    rows = "\n".join(f"| {name} | {count} |" for name, count in counts.items())
    problems = summary.get("problems") or []
    form = summary.get("form")
    notes = (f"form {form} of 4, {summary.get('characters', 0):,} of {summary.get('budget', 0):,} characters"
             if form else f"**do not fit** ({summary.get('characters', 0):,} characters)")
    lines = [
        MARKER,
        f"Release **{summary['version']}** (after {summary['previous']}): {summary['bump']}.",
        "",
        "| Category | Entries |", "|---|---|", rows,
        "",
        f"- Release notes: {notes}. The full section is this PR's change to `dokimi/CHANGELOG.md`;"
        " edit it there and the notes follow.",
        f"- Entries without a bold lead-in: {summary.get('entries_without_lead_in', 0)} "
        "(the shortened notes show their first sentence instead).",
        f"- Release gate dry run on this branch: {gate_url or 'not started'}.",
        "",
        "Merging starts the release: the gate runs again on the merge commit, then the Release is created and,"
        " after the `pypi` approval, uploaded. Close this PR with the `skip-release` label to skip this cycle.",
    ]
    if problems:
        lines += ["", "**Problems found:**", *[f"- {p}" for p in problems]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("decide")
    d.add_argument("--state", type=Path, required=True)
    b = sub.add_parser("body")
    b.add_argument("--summary", type=Path, required=True)
    b.add_argument("--gate-url", default="")
    args = parser.parse_args(argv)
    if args.command == "decide":
        print(json.dumps(decide(json.loads(args.state.read_text(encoding="utf-8")))))
    else:
        sys.stdout.write(body(json.loads(args.summary.read_text(encoding="utf-8")), args.gate_url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
