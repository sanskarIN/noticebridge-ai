"""Private opt-in calibrated V6. Existing model plus bounded clause ambiguity safety."""
import hashlib
import json
import os
from pathlib import Path
import threading

from ._trained_reader_v3 import Reader, decide
from ._conservative_guard_v31 import apply as apply_v31
from ._clause_guard_v6 import apply_guard

asset_dir = os.getenv("NOTICEBRIDGE_TRAINED_MODEL_DIR")
if not asset_dir:
    raise ImportError("NOTICEBRIDGE_TRAINED_MODEL_DIR is required")
asset = Path(asset_dir)
EXPECTED = {
    "model.onnx":"4db70e7a019e32bf652fb9d30a5c24d18b6949fae2f1dd00d9fe6d43052b77cd",
    "tokenizer.json":"7b62d797c95d1563d3467f48daad0eca3e150f2d587e7e687b557c9ef1b25473",
    "calibration-v3.json":"3ceb1625928b6587a090f8237e689747cf0e4e10607a1e47a4ffbbc611b9567a",
    "calibration-v6.json":"dd48d7e954efaac7688518deb63448f7289f83c36693ea2a9c44398c656b330e",
}
for name,digest in EXPECTED.items():
    try:
        with (asset/name).open("rb") as stream:
            found=hashlib.file_digest(stream,"sha256").hexdigest()
    except OSError as error:
        raise ImportError("Missing pinned windowed-QA model asset") from error
    if found!=digest:
        raise ImportError("Unverified windowed-QA model asset")
base_weights=json.loads((asset/"calibration-v3.json").read_text(encoding="utf-8"))["weights"]
guard_weights=json.loads((asset/"calibration-v6.json").read_text(encoding="utf-8"))
reader=Reader(asset)
lock=threading.Lock()


def predict(row):
    if not lock.acquire(blocking=False):
        return {"id":row["id"],"status":"abstain","citations":[]}
    try:
        before=apply_v31(row,decide(row,reader.extract(row),base_weights))
        return apply_guard(reader,row,before,guard_weights)
    finally:
        lock.release()
