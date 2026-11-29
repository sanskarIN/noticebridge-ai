"""Compare two pinned inventories and identify dependency-invalidated artifacts.

This compares manifest claims, not file contents or semantic document changes.
A matching artifact digest does not imply that an earlier audit remains valid
when any of its declared upstream artifacts changed.
"""

from .chat_collection_bundle import ARTIFACTS, Pin, digest, parse_manifest

FORMAT = "noticebridge-collection-bundle-difference"
POLICY = "Manifest inventory differences only; not artifact validation or semantic comparison."


def ancestors(role: str) -> frozenset[str]:
    """Return all transitive upstream roles in the fixed artifact graph."""
    result = set()
    pending = list(ARTIFACTS[role].dependencies)
    while pending:
        current = pending.pop()
        if current not in result:
            result.add(current)
            pending.extend(ARTIFACTS[current].dependencies)
    return frozenset(result)


def pin_details(pin: Pin | None) -> dict | None:
    if pin is None:
        return None
    return {"bytes": pin.size, "sha256": pin.sha256}


def compare_manifests(baseline_raw: bytes, candidate_raw: bytes) -> dict:
    baseline = {pin.role: pin for pin in parse_manifest(baseline_raw)}
    candidate = {pin.role: pin for pin in parse_manifest(candidate_raw)}
    roles = sorted(baseline.keys() | candidate.keys())
    states = {}
    for role in roles:
        before, after = baseline.get(role), candidate.get(role)
        if before is None:
            state = "added"
        elif after is None:
            state = "removed"
        elif before == after:
            state = "unchanged"
        else:
            state = "changed"
        states[role] = state
    changed = {role for role, state in states.items() if state != "unchanged"}
    rows = []
    counts = dict.fromkeys(("added", "removed", "changed", "unchanged"), 0)
    stale = []
    recheck = []
    for role in roles:
        state = states[role]
        upstream = sorted(ancestors(role) & changed)
        requires_recheck = role in candidate and (state != "unchanged" or bool(upstream))
        unchanged_with_changed_dependencies = state == "unchanged" and bool(upstream)
        if requires_recheck:
            recheck.append(role)
        if unchanged_with_changed_dependencies:
            stale.append(role)
        counts[state] += 1
        rows.append({
            "role": role,
            "state": state,
            "baseline": pin_details(baseline.get(role)),
            "candidate": pin_details(candidate.get(role)),
            "changed_upstream_roles": upstream,
            "unchanged_with_changed_dependencies": unchanged_with_changed_dependencies,
            "requires_recheck": requires_recheck,
        })
    baseline_hash = digest(baseline_raw)
    candidate_hash = digest(candidate_raw)
    return {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "artifact_bytes_verified": False,
        "manifest_authenticated": False,
        "previous_audit_reused": False,
        "semantic_changes_verified": False,
        "baseline_manifest_sha256": baseline_hash,
        "candidate_manifest_sha256": candidate_hash,
        "exact_manifest_bytes_match": baseline_hash == candidate_hash,
        "inventory_matches": not changed,
        "counts": counts,
        "recheck_roles": recheck,
        "unchanged_roles_with_changed_dependencies": stale,
        "artifacts": rows,
    }
