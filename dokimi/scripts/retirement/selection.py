# Copyright (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Choose a removable set from reviewed, unprotected cases with complete evidence."""

from collections import Counter, defaultdict


def spare_set(footprints, catches, eligible, issue_linked, seconds):
    """Keep a same-path witness and a witness for every caught change, across the entire set.

    The caller supplies the reviewed eligibility list and a complete matrix. An empty
    catch set belongs to the weak-test review, where a person decides whether to repair it.
    """
    peers = defaultdict(set)
    for case, footprint in footprints.items():
        peers[footprint].add(case)
    counts = Counter(break_id for breaks in catches.values() for break_id in breaks)
    removed = {}
    order = sorted(eligible, key=lambda case: (case in issue_linked, -seconds[case], case))
    for case in order:
        footprint = footprints[case]
        breaks = catches.get(case, set())
        group = peers[footprint]
        if not footprint or not breaks or len(group) <= 1 or any(counts[i] <= 1 for i in breaks):
            continue
        group.remove(case)
        counts.subtract(breaks)
        removed[case] = footprint
    return {case: min(peers[foot], key=lambda t: (t not in issue_linked, seconds[t], t))
            for case, foot in removed.items()}
