"""Create deterministic synthetic revision exports for browser parser regression tests.

Synthetic examples are not issuer notices, independent held-out labels, or
real-world accuracy evidence. Runs without network services or external APIs.
"""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "backend" / "tests"))

from noticebridge.revision_chain import analyze_revision_chain, prepare_chain
from test_revision_chain import mapping, series


def main():
    reports = series()
    directory = Path(__file__).resolve().parent
    source = [
        ("synthetic-index.json", prepare_chain(reports)),
        ("synthetic-audit.json", analyze_revision_chain(reports, mapping(reports))),
    ]
    for name, data in source:
        destination = directory / name
        if destination.exists() and os.environ.get("NOTICEBRIDGE_FIXTURE_REGEN") != "1":
            raise RuntimeError("Refusing to overwrite a committed synthetic fixture")
        destination.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("Generated two non-authoritative synthetic revision fixtures")


if __name__ == "__main__":
    main()
