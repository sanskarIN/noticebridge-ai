"""Probe a clean, already-running native desktop runtime with generated PDFs only."""

import argparse
import contextlib
import http.client
import json
import math
import re
import secrets


class QualificationError(RuntimeError):
    """A required desktop HTTP acceptance condition did not hold."""


def make_pdf(line):
    if not re.fullmatch(r"Application fee: Rs\. [0-9]+", line):
        raise ValueError("Only the synthetic fixture format is permitted")
    stream = f"BT /F1 16 Tf 60 730 Td ({line}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{i} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(pdf)


def comparison_fixture(nonce):
    fees = [5000 + secrets.randbelow(4000), 10000 + secrets.randbelow(4000)]
    parts = []
    expected = {}
    for role, fee in zip(("original", "revised"), fees, strict=True):
        name = f"synthetic-{role}-{nonce}.pdf"
        line = f"Application fee: Rs. {fee}"
        expected[role] = (name, line)
        parts.extend([
            f'--{nonce}\r\nContent-Disposition: form-data; name="{role}"; filename="{name}"\r\n'
            'Content-Type: application/pdf\r\n\r\n'.encode("ascii"),
            make_pdf(line), b"\r\n",
        ])
    for key in ("enable_ocr", "enable_semantic"):
        parts.append(
            f'--{nonce}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\nfalse\r\n'
            .encode("ascii")
        )
    parts.append(f"--{nonce}--\r\n".encode("ascii"))
    return b"".join(parts), expected


def request(port, method, path, *, host=None, origin=None, body=None, boundary=None):
    # Construct the connection directly: no environment proxy or redirect handling.
    headers = {"Host": host or f"127.0.0.1:{port}", "Accept-Encoding": "identity"}
    if origin is not None:
        headers["Origin"] = origin
    if boundary:
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=55)) as conn:
        conn.request(method, path, body, headers)
        with conn.getresponse() as response:
            limit = 2 * 1024 * 1024
            data = response.read(limit + 1)
            require(len(data) <= limit, "Probe response exceeded size limit")
            return response.status, response.headers, data


def require(observation, description):
    if not observation:
        raise QualificationError(description)


def check_report(report, expected):
    findings = report.get("findings") if isinstance(report, dict) else None
    require(isinstance(findings, list), "Comparison response lacks findings")
    matches = [
        f for f in findings if isinstance(f, dict) and f.get("category") == "fee"
        and f.get("status") == "confirmed_change" and f.get("match_method") == "deterministic"
    ]
    require(len(matches) == 1, "Expected exactly one deterministic confirmed fee finding")
    for role, (name, line) in expected.items():
        evidence = matches[0].get(role)
        require(isinstance(evidence, dict), f"Missing {role} evidence")
        require(
            (evidence.get("document_id"), evidence.get("filename"), evidence.get("page"),
             evidence.get("text"), evidence.get("extraction_method"))
            == (role, name, 1, line, "native") and type(evidence.get("page")) is int,
            f"{role} evidence does not exactly match the submitted PDF",
        )
        bbox = evidence.get("bbox")
        require(
            isinstance(bbox, list) and len(bbox) == 4
            and all(type(value) in (float, int) and math.isfinite(value) for value in bbox)
            and 0 <= bbox[0] < bbox[2] <= 612 and 0 <= bbox[1] < bbox[3] <= 792,
            f"{role} PDF coordinates are invalid",
        )


def qualify(port, version):
    require(type(port) is int and 1024 <= port <= 65535, "Choose the native app's nonprivileged port")
    nonce = secrets.token_hex(16)
    body, expected = comparison_fixture(nonce)
    origin = f"http://127.0.0.1:{port}"
    status, headers, page = request(port, "GET", "/")
    require(status == 200 and headers.get_content_type() == "text/html" and b"NoticeBridge" in page,
            "No NoticeBridge HTML on the same origin")
    status, headers, raw = request(port, "GET", "/api/health")
    require(status == 200 and headers.get_content_type() == "application/json",
            "Live comparison API unavailable")
    require(json.loads(raw) == {"status": "ok", "version": version}, "Unexpected API version")
    status, _, _ = request(port, "GET", "/api/health", host="qualification.invalid")
    require(status in (400, 403, 421), "Unexpected Host was not rejected")
    status, _, _ = request(port, "POST", "/api/compare", origin="https://qualification.invalid",
                           body=body, boundary=nonce)
    require(status in (400, 403), "Unexpected browser Origin was not rejected")
    status, headers, raw = request(port, "POST", "/api/compare", origin=origin,
                                   body=body, boundary=nonce)
    require(status == 200 and headers.get_content_type() == "application/json",
            "Same-origin PDF comparison failed")
    require("no-store" in headers.get("Cache-Control", "").lower().split(", "),
            "Live result is missing no-store")
    check_report(json.loads(raw), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--version", required=True, help="Expected /api/health product version")
    args = parser.parse_args()
    try:
        qualify(args.port, args.version)
    except (QualificationError, OSError, http.client.HTTPException, ValueError) as exc:
        parser.exit(1, f"Desktop HTTP acceptance failed ({type(exc).__name__}): "
                       f"{exc if isinstance(exc, QualificationError) else 'local probe error'}\n")
    print("PASS: same-origin desktop page/API, Host/Origin policy and native two-PDF evidence")


if __name__ == "__main__":
    main()