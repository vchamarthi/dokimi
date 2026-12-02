# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Review proposed updates to the vendor packs used by repository scans."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

import httpx

from dokimi.utils import InputError


def cmd_refresh(args: argparse.Namespace) -> None:
    from dokimi.repos.vendor_rules import packs
    from dokimi.repos.vendor_rules.refresh import propose

    today = datetime.now(timezone.utc).date()
    catalog = packs()
    vendors = args.vendor or sorted(catalog)
    failed = []
    for vendor in dict.fromkeys(vendors):
        if vendor not in catalog:
            raise InputError(f"Unknown rule pack {vendor!r}. Available: {', '.join(catalog)}")
        pack = catalog[vendor]
        if args.due and today.toordinal() % pack["cadence_days"]:
            continue
        try:
            patch, notes = propose(vendor, pack, today)
        except (httpx.HTTPError, ValueError) as exc:
            failed.append(f"{vendor}: {exc}")
            continue
        for note in notes:
            print(f"{vendor}: {note}", file=sys.stderr)
        sys.stdout.write(patch)
    if failed:
        raise InputError("\n".join(failed))


def register(sub) -> None:
    group = sub.add_parser("rules", help="Review the vendor rules used by repository scans.")
    commands = group.add_subparsers(dest="rules_cmd", required=True)
    refresh = commands.add_parser("refresh", help="Print a proposed patch from official sources.")
    refresh.add_argument("--vendor", metavar="VENDOR", action="append", help="Select a vendor pack; repeatable.")
    refresh.add_argument("--due", action="store_true", help="Only check packs scheduled for this UTC day.")
    refresh.set_defaults(func=cmd_refresh)
