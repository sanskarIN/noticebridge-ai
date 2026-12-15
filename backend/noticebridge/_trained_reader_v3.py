"""Offline experimental PDF QA reader: cover all tokens or abstain."""
import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

MAX_WINDOWS = 8  # request-wide, not a per-document multiplication
MAX_DOC_CHARS = 22000
MAX_QUESTION_CHARS = 500
MAX_QUESTION_TOKENS = 96
WINDOW_TOKENS = 384
OVERLAP = 80
MAX_SPAN = 19


@dataclass(frozen=True)
class Candidate:
    quote: str
    start: int
    end: int
    margin: float
    token_count: int


class Reader:
    def __init__(self, assets):
        assets = Path(assets)
        self.tokenizer = Tokenizer.from_file(str(assets / "tokenizer.json"))
        self.tokenizer.no_truncation()
        self.tokenizer.no_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(assets / "model.onnx"), sess_options=opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = tuple(x.name for x in self.session.get_inputs())

    def layout(self, question, docs):
        if not isinstance(question, str) or not 0 < len(question) <= MAX_QUESTION_CHARS:
            return None
        if not 1 <= len(docs) <= 2 or len({d["id"] for d in docs}) != len(docs):
            return None
        if any(not isinstance(d["text"], str) or not 0 < len(d["text"]) <= MAX_DOC_CHARS
               for d in docs):
            return None
        q = self.tokenizer.encode(question, add_special_tokens=False)
        if not 0 < len(q.ids) <= MAX_QUESTION_TOKENS:
            return None
        encoded = [self.tokenizer.encode(d["text"], add_special_tokens=False) for d in docs]
        if any(not e.ids for e in encoded):
            return None
        # Tokenize once per entire document; slicing encoded context preserves
        # absolute original offsets and every token, including boundary pieces.
        # RoBERTa paired formatting is cls,Q,sep,sep,D,sep; verify at runtime.
        example = self.tokenizer.encode(question, "test")
        q_indices = [i for i, s in enumerate(example.sequence_ids) if s == 0]
        d_indices = [i for i, s in enumerate(example.sequence_ids) if s == 1]
        if not d_indices or not q_indices or [example.ids[i] for i in q_indices] != q.ids:
            return None
        start, end = d_indices[0], d_indices[-1] + 1
        prefix, suffix = example.ids[:start], example.ids[end:]
        capacity = WINDOW_TOKENS - len(prefix) - len(suffix)
        if capacity <= OVERLAP:
            return None
        chunks = []
        for d, e in zip(docs, encoded):
            windows = []
            tokens, offsets = e.ids, e.offsets
            i = 0
            while True:
                j = min(i + capacity, len(tokens))
                windows.append((prefix + tokens[i:j] + suffix, start, offsets[i:j]))
                if len(windows) + sum(len(x[1]) for x in chunks) > MAX_WINDOWS:
                    return None
                if j == len(tokens):
                    break
                i = j - OVERLAP
            chunks.append((d, windows))
        return chunks

    def score(self, text, window, breaks):
        ids, start, offsets = window
        args = {"input_ids": ids, "attention_mask": [1] * len(ids),
                "token_type_ids": [0] * len(ids)}
        s, t = (a[0] for a in self.session.run(
            None, {k: np.asarray([args[k]], dtype=np.int64) for k in self.inputs}))
        null = float(s[0] + t[0])
        if not math.isfinite(null) or not np.isfinite(s).all() or not np.isfinite(t).all():
            return []
        proposals = {}
        lines = [bisect_right(breaks, a) for a, _ in offsets]
        for i, (a, b0) in enumerate(offsets):
            if a >= b0:
                continue
            best = None
            for j in range(i, min(len(offsets), i + MAX_SPAN)):
                aj, b = offsets[j]
                if lines[i] != lines[j]:
                    break
                if b <= aj or not 0 <= a < b <= len(text):
                    continue
                quote = text[a:b]
                if "\n" in quote or "\r" in quote or not quote.strip():
                    continue
                score = float(s[start + i] + t[start + j]) - null
                item = Candidate(quote, a, b, score, j - i + 1)
                if best is None or order(item) > order(best):
                    best = item
            if best:
                proposals[(best.start, best.end)] = best
        return sorted(proposals.values(), key=order, reverse=True)[:4]

    def extract(self, row):
        chunks = self.layout(row["question"], row["documents"])
        if not chunks:
            return None
        results = []
        for doc, windows in chunks:
            text = doc["text"]
            breaks = [m.start() for m in re.finditer("[\r\n]", text)]
            hits = [self.score(text, window, breaks) for window in windows]
            flat = [c for group in hits for c in group]
            if not flat or any(not group for group in hits):
                return None
            best = max(flat, key=order)
            support = sum(any((c.start, c.end) == (best.start, best.end) for c in group)
                          for group in hits)
            # Redundant overlap hits are not separate corroborating sources.
            runner = max((c.margin for c in flat if c.end <= best.start or c.start >= best.end),
                         default=best.margin)
            competing = max((c for c in flat if not (c.end > best.start and c.start < best.end)),
                            key=order, default=None)
            features = (1., best.margin / 8, best.token_count / MAX_SPAN,
                        math.log(len(windows)), min(2., (best.margin - runner) / 8),
                        float(support > 1))
            results.append((doc["id"], best, features, competing, len(windows)))
        return results


def order(c):
    return (c.margin, -c.start, -c.end)


def sigmoid(z):
    return 1. / (1. + math.exp(-max(-40., min(40., z))))


def normalize(text):
    return " ".join(text.casefold().split()).strip(" .,:;")


def decide(row, results, weights, threshold=.65):
    decision = {"id": row["id"], "status": "abstain", "citations": []}
    if not results:
        return decision
    accepted = []
    for doc, c, features, competing, windows in results:
        if weights is not None:
            keep = sigmoid(sum(a*b for a,b in zip(weights,features,strict=True))) >= threshold
        else:
            keep = c.margin > 0
        if not keep:
            continue
        # Competing disjoint same-document lines cannot establish recency.
        # Suppress close strong discrepancies, not merely split token variants.
        if (competing and normalize(c.quote) != normalize(competing.quote)
                and min(c.margin, competing.margin) >= 3.
                and 0 <= c.margin - competing.margin <= 1.25
                and not (normalize(c.quote) in normalize(competing.quote)
                         or normalize(competing.quote) in normalize(c.quote))):
            return decision
        accepted.append(dict(document_id=doc, start=c.start, end=c.end, quote=c.quote))
    if len(accepted) != len(results):
        return decision
    distinct = {normalize(c["quote"]) for c in accepted}
    decision.update(status="conflict" if len(distinct) > 1 else "answer",
                    citations=accepted if len(distinct) > 1 else accepted[:1])
    return decision
