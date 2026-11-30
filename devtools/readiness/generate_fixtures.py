"""Regenerate fictional readiness test fixtures from the real Python gate engine.

Usage from backend/: PYTHONPATH=.:tests python ../devtools/readiness/generate_fixtures.py
The synthetic fixtures contain no real PDF bytes, reviewer identities, or
actual GenHacks release approval. They must never be used as release evidence.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from release_fixtures import inputs, relaxed_thresholds
from noticebridge.release_gate import assess

DEST = Path(__file__).resolve().parent


def main():
    strict = replace(
        relaxed_thresholds(),
        min_material_change_recall=0.25,
        min_question_precision=0.95,
        min_source_search_recall=0.9,
        require_four_ci_jobs=True,
        require_manual_windows_smoke=True,
        require_threat_model_review=True,
        require_demo_permissions=True,
    )
    registry, plan, candidate, reviews = inputs(thresholds=strict)
    initial = assess(plan, registry, candidate, reviews)
    assert not initial["release_approved"]
    assert initial["failed_gates"]
    after = dict(candidate)
    after["ci_jobs"] = {name: "passed" for name in candidate["ci_jobs"]}
    after["manual_windows_smoke"] = True
    after["threat_model_manually_reviewed"] = True
    after["demo_reuse_permissions_checked"] = True
    current = assess(plan, registry, after, reviews)
    assert not current["release_approved"]
    assert len(current["failed_gates"]) < len(initial["failed_gates"])
    for name, assessment in (("fictional-before.json", initial),
                             ("fictional-after.json", current)):
        (DEST / name).write_text(json.dumps(assessment, sort_keys=True,
                                           separators=(",", ":")) + "\n", encoding="utf-8")
    print("Fictional assessment fixture pair regenerated; no release approval granted.")


if __name__ == "__main__":
    main()
