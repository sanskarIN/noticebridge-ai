"""Build fictional cross-runtime test data with the production Python planner."""

import json
import sys
from pathlib import Path

from noticebridge.chat_collection_bundle import canonical_json, digest
from noticebridge.chat_collection_relocation import (
    Coordinate,
    Corpus,
    Document,
    Fragment,
    Pair,
    Reference,
    plan_relocation,
)
from noticebridge.chat_collection_relocation_selection import Decision, selection_bytes

A, B, C, D = (key * 64 for key in "abcd")


def snapshot(documents):
    sources = []
    corpus = []
    for key, values, limited in documents:
        passages = [{"role": "original", "page": page, "ordinal": ordinal, "text": text}
                    for page, ordinal, text in values]
        physical = max((page for page, _, _ in values), default=1)
        missing = sorted(set(range(1, physical + 1)) - {row["page"] for row in passages})
        sources.append({
            "format": "noticebridge-native-corpus-snapshot", "version": 1,
            "policy": "Private native extracted text; geometry is a layout hint; not certified PDF transcription.",
            "authority_verified": False,
            "sources": [{"role": "original", "sha256": key, "page_count": physical,
                         "processed_pages": physical, "missing_pages": missing,
                         "limited_pages": [1] if limited else [], "limited": limited,
                         "passages": passages}],
        })
        corpus.append(Document(key, tuple(Fragment(Coordinate(key, page, ordinal), text)
                                          for page, ordinal, text in values), not limited and not missing))
    wire = {"format": "noticebridge-collection-native-snapshot", "version": 1,
            "policy": "Private native text and geometry; not certified transcription or issuer authenticity.",
            "authority_verified": False, "sources": sources}
    raw = (json.dumps(wire, ensure_ascii=False, indent=2) + "\n").encode()
    return raw, Corpus(digest(raw), tuple(corpus))


def main(destination: Path):
    left_raw, left = snapshot([
        (A, [(1, 1, "Fictional fee: INR 500"), (1, 2, "Repeated"), (1, 3, "Moved 𐀀"),
             (1, 4, "Changed"), (1, 5, "Collision"), (1, 6, "Collision"), (1, 40, "Many")], False),
        (B, [(1, 1, "Unmapped")], False),
    ])
    right_raw, right = snapshot([
        (C, [(1, 1, "Fictional fee: INR 500"), (1, 2, "Repeated"), (1, 3, "Repeated"),
             (1, 4, "Collision"), *[(1, i, "Many") for i in range(10, 51)], (2, 1, "Moved 𐀀")], True),
        (D, [(1, 1, "Unmapped"), (1, 2, "Changed")], False),
    ])
    refs = tuple(Reference(fragment.coordinate, "annotation") for document in left.documents
                 for fragment in document.fragments)
    refs += (Reference(Coordinate(A, 1, 1), "citation"), Reference(Coordinate(A, 1, 1), "label"))
    result = plan_relocation(left, right, (Pair(A, C),), refs)
    result.update(packet_sha256="1" * 64, labels_sha256="2" * 64,
                  packet_structural_audit_performed=True, label_coordinates_checked=True)
    raw = canonical_json(result)
    selection = selection_bytes(digest(raw), (
        Decision(Coordinate(A, 1, 1), Coordinate(C, 1, 1)),
        Decision(Coordinate(A, 1, 3), Coordinate(C, 2, 1)),
        Decision(Coordinate(B, 1, 1), None),
    ))
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in {"left.json": left_raw, "right.json": right_raw,
                       "plan.json": raw, "selection.json": selection}.items():
        (destination / name).write_bytes(data)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
