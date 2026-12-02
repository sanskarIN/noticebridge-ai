"""Conservative literal evidence relocation between two validated snapshots.

The pure planning core never interprets document meaning, matches amended
values, transfers approvals, or searches an implicitly chosen document.
A caller explicitly identifies each old/new document pair. Coordinates are
only suggestions for fresh review; exact text is not proof of equivalence.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal

from .chat_collection_bundle import canonical_json, digest, fail, validate_digest

MAX_DOCUMENTS = 6
MAX_FRAGMENTS = 18_000
MAX_REFERENCES = 6_000
MAX_CANDIDATES = 24
MAX_PLAN_BYTES = 16 * 1024 * 1024
FORMAT = "noticebridge-collection-evidence-relocation"
POLICY = "Literal candidate coordinates only; no approval transfer, equivalence or authority claim."
KINDS = ("annotation", "citation", "label")
STATES = ("same_coordinate", "unique_literal", "ambiguous", "not_found", "unmapped")
Kind = Literal["annotation", "citation", "label"]


@dataclass(frozen=True, order=True)
class Coordinate:
    document_id: str
    page: int
    ordinal: int

    def wire(self) -> dict:
        return {"document_id": self.document_id, "page": self.page, "ordinal": self.ordinal}


@dataclass(frozen=True)
class Fragment:
    coordinate: Coordinate
    text: str

    @property
    def text_sha256(self) -> str:
        return digest(self.text.encode("utf-8"))


@dataclass(frozen=True)
class Document:
    id: str
    fragments: tuple[Fragment, ...]
    unlimited: bool


@dataclass(frozen=True)
class Corpus:
    sha256: str
    documents: tuple[Document, ...]


@dataclass(frozen=True)
class Pair:
    left: str
    right: str


@dataclass(frozen=True)
class Reference:
    coordinate: Coordinate
    kind: Kind


def integer(value, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        fail()
    return value


def validate_coordinate(value: Coordinate) -> None:
    if not isinstance(value, Coordinate):
        fail()
    validate_digest(value.document_id)
    integer(value.page, 1, 80)
    integer(value.ordinal, 1, 999_999)


def index_corpus(corpus: Corpus) -> tuple[dict[str, Document], dict[Coordinate, Fragment]]:
    if not isinstance(corpus, Corpus):
        fail()
    validate_digest(corpus.sha256)
    if type(corpus.documents) is not tuple or not 1 <= len(corpus.documents) <= MAX_DOCUMENTS:
        fail()
    documents = {}
    fragments = {}
    total_units = 0
    for document in corpus.documents:
        if not isinstance(document, Document):
            fail()
        validate_digest(document.id)
        if document.id in documents or type(document.unlimited) is not bool:
            fail()
        if type(document.fragments) is not tuple or len(document.fragments) > 6000:
            fail()
        previous = (0, 0)
        source_units = 0
        for fragment in document.fragments:
            if not isinstance(fragment, Fragment):
                fail()
            coordinate = fragment.coordinate
            validate_coordinate(coordinate)
            key = (coordinate.page, coordinate.ordinal)
            if coordinate.document_id != document.id or key <= previous:
                fail()
            if type(fragment.text) is not str or not fragment.text:
                fail()
            try:
                units = len(fragment.text.encode("utf-16-le")) // 2
            except UnicodeError:
                fail()
            if not 1 <= units <= 900:
                fail()
            source_units += units
            total_units += units
            if source_units > 800_000 or total_units > 2_000_000:
                fail()
            previous = key
            fragments[coordinate] = fragment
            if len(fragments) > MAX_FRAGMENTS:
                fail()
        documents[document.id] = document
    return documents, fragments


def validate_pairs(
    pairs: tuple[Pair, ...], left: dict[str, Document], right: dict[str, Document],
) -> dict[str, str]:
    if type(pairs) is not tuple or len(pairs) > MAX_DOCUMENTS:
        fail()
    result = {}
    used = set()
    for pair in pairs:
        if not isinstance(pair, Pair):
            fail()
        validate_digest(pair.left)
        validate_digest(pair.right)
        if pair.left not in left or pair.right not in right or pair.left in result or \
            pair.right in used:
            fail()
        result[pair.left] = pair.right
        used.add(pair.right)
    return result


def group_references(
    references: tuple[Reference, ...], fragments: dict[Coordinate, Fragment],
) -> dict[Coordinate, Counter]:
    if type(references) is not tuple or len(references) > MAX_REFERENCES:
        fail()
    result = defaultdict(Counter)
    for reference in references:
        if not isinstance(reference, Reference):
            fail()
        validate_coordinate(reference.coordinate)
        if reference.coordinate not in fragments or reference.kind not in KINDS:
            fail()
        result[reference.coordinate][reference.kind] += 1
    return dict(result)


def literal_index(documents: dict[str, Document], selected: set[str]) -> dict[str, dict[str, list]]:
    """Index once per mapped target, preserving physical coordinate order."""
    output = {}
    for key in selected:
        rows = defaultdict(list)
        for fragment in documents[key].fragments:
            rows[fragment.text].append(fragment.coordinate)
        output[key] = dict(rows)
    return output


def row_for(
    coordinate: Coordinate, fragment: Fragment, counts: Counter, target: str | None,
    right: dict[str, Document], indexed: dict[str, dict[str, list]],
) -> dict:
    matches = [] if target is None else indexed[target].get(fragment.text, [])
    same = None if target is None else Coordinate(target, coordinate.page, coordinate.ordinal)
    # Even an exact-coordinate repeat is ambiguous if there are several
    # literal matches in the mapped document. Do not silently privilege it.
    if target is None:
        state = "unmapped"
    elif not matches:
        state = "not_found"
    elif len(matches) > 1:
        state = "ambiguous"
    elif matches[0] == same:
        state = "same_coordinate"
    else:
        state = "unique_literal"
    # Include the old coordinate when present, even if it falls beyond the
    # ordinary preview cap. Keep candidate order otherwise deterministic.
    shown = matches[:MAX_CANDIDATES]
    if same in matches and same not in shown:
        shown = [*shown[:-1], same]
    return {
        "source": coordinate.wire(),
        "text_sha256": fragment.text_sha256,
        "reference_counts": dict.fromkeys(KINDS, 0) | dict(counts),
        "target_document_id": target,
        "target_coverage_unlimited": None if target is None else right[target].unlimited,
        "state": state,
        "candidate_count": len(matches),
        "candidates_truncated": len(matches) > len(shown),
        "same_coordinate_present": same in matches,
        "candidates": [candidate.wire() for candidate in shown],
        "unique_target_collision": False,
        "fresh_review_required": True,
    }


def plan_relocation(
    left: Corpus, right: Corpus, pairs: tuple[Pair, ...], references: tuple[Reference, ...],
) -> dict:
    old, old_fragments = index_corpus(left)
    new, _ = index_corpus(right)
    mapping = validate_pairs(pairs, old, new)
    grouped = group_references(references, old_fragments)
    indexed = literal_index(new, set(mapping.values()))
    rows = [row_for(key, old_fragments[key], grouped[key], mapping.get(key.document_id),
        new, indexed)
            for key in sorted(grouped)]
    # Two distinct old coordinates must not silently collapse onto one new
    # coordinate. References to the same old coordinate were grouped above.
    unique_targets = Counter(
        tuple(row["candidates"][0].values()) for row in rows
        if row["state"] in ("same_coordinate", "unique_literal")
    )
    for row in rows:
        if row["state"] in ("same_coordinate", "unique_literal"):
            row["unique_target_collision"] = \
                unique_targets[tuple(row["candidates"][0].values())] > 1
    totals = Counter(row["state"] for row in rows)
    result = {
        "format": FORMAT,
        "version": 1,
        "policy": POLICY,
        "authority_verified": False,
        "answer_accuracy_verified": False,
        "native_extraction_replayed": False,
        "pdf_bytes_verified": False,
        "semantic_equivalence_verified": False,
        "previous_approval_transferred": False,
        "left_snapshot_sha256": left.sha256,
        "right_snapshot_sha256": right.sha256,
        "pairs": [{"left": key, "right": mapping[key]} for key in sorted(mapping)],
        "counts": dict.fromkeys(STATES, 0) | dict(totals),
        "reference_count": len(references),
        "distinct_references": len(rows),
        "collision_rows": sum(row["unique_target_collision"] for row in rows),
        "truncated_rows": sum(row["candidates_truncated"] for row in rows),
        "rows": rows,
    }
    if len(canonical_json(result)) > MAX_PLAN_BYTES:
        fail()
    return result
