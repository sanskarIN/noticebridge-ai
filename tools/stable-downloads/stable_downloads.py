"""Qualify real, already published NoticeBridge stable downloads from review evidence."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import html
import json
import os
import re
import stat
import sys
from pathlib import Path

REPO = "sanskarIN/noticebridge-ai"
GITHUB = f"https://github.com/{REPO}"
STABLE_VERSION = re.compile(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", re.ASCII)
REVISION = re.compile(r"[0-9a-f]{40}", re.ASCII)
DIGEST = re.compile(r"[0-9a-f]{64}", re.ASCII)
OPENPGP = re.compile(r"(?:[0-9A-F]{40}|[0-9A-F]{64})", re.ASCII)
TEAM = re.compile(r"[A-Z0-9]{10}", re.ASCII)
MAX_JSON = 1024 * 1024
MAX_DOWNLOAD = 1024 * 1024 * 1024
MAX_SIGNATURE = 1024 * 1024

# Stable package contract. These are not current offerings.
PLATFORMS = {
    "windows-x64": ("Windows x64", "msi", "authenticode", "Get-AuthenticodeSignature"),
    "linux-x64": ("Linux x64", "tar.gz", "openpgp-detached", "gpgv"),
    "macos-arm64": ("macOS Apple Silicon", "pkg", "developer-id-installer", "pkgutil"),
    "macos-x64": ("macOS Intel", "pkg", "developer-id-installer", "pkgutil"),
}
EMPTY = {"schema": 1, "state": "unavailable", "offers": []}


def record(value, fields: set[str], label: str) -> dict:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError(f"{label} has unsupported or missing fields")
    return value


def object_value(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError(f"duplicate JSON key: {k}")
        result[k] = v
    return result


def read_json(path: Path):
    with path.open("rb") as source:
        data = source.read(MAX_JSON + 1)
    if len(data) > MAX_JSON:
        raise ValueError(f"JSON too large: {path.name}")
    return json.loads(data, object_pairs_hook=object_value)


def matches(pattern: re.Pattern, value) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def check_schema(value, label):
    if type(value) is not int or value != 1:
        raise ValueError(f"{label} schema not supported")


def expected_file(version: str, target: str) -> str:
    return f"NoticeBridge-{version}-{target}.{PLATFORMS[target][1]}"


def checked_time(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value
    ):
        raise ValueError("release publication time must be whole-second UTC")
    parsed = dt.datetime.fromisoformat(value)
    if parsed > dt.datetime.now(dt.timezone.utc):
        raise ValueError("release publication time is in the future")
    return value


def no_links(path: Path) -> os.stat_result:
    attributes = path.lstat()
    if (path.is_symlink()
            or getattr(attributes, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)):
        raise ValueError("verification input cannot be a symbolic link or junction")
    return attributes


def asset_downloads(git_release: dict) -> dict:
    entries = git_release.get("assets")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 256:
        raise ValueError("GitHub release asset list missing or excessive")
    result = {}
    names = set()
    ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("invalid GitHub release asset record")
        name = entry.get("name")
        asset_id = entry.get("id")
        if (not isinstance(name, str) or not name or len(name) > 160
                or type(asset_id) is not int or asset_id < 1
                or name.casefold() in names or asset_id in ids):
            raise ValueError("invalid or duplicate release asset identity")
        names.add(name.casefold())
        ids.add(asset_id)
        result[name] = entry
    return result


def inspect_asset(expected_name: str, entries: dict, root: Path, version: str,
                  size_cap: int) -> dict:
    item = entries.get(expected_name)
    if item is None:
        raise ValueError(f"expected asset missing from the stable GitHub release: {expected_name}")
    size = item.get("size")
    digest = item.get("digest")
    url = f"{GITHUB}/releases/download/v{version}/{expected_name}"
    if (item.get("state") != "uploaded" or item.get("browser_download_url") != url
            or type(size) is not int or not 0 < size <= size_cap
            or not isinstance(digest, str) or not digest.startswith("sha256:")
            or not DIGEST.fullmatch(digest[7:])):
        raise ValueError(f"invalid release asset URL, state, size, or digest: {expected_name}")
    path = root / expected_name
    attrs = no_links(path)
    if not stat.S_ISREG(attrs.st_mode) or attrs.st_size != size:
        raise ValueError(f"wrong local size or file type: {expected_name}")
    marker = b""
    if expected_name.endswith(".msi"):
        marker = bytes.fromhex("d0cf11e0a1b11ae1")
    elif expected_name.endswith(".pkg"):
        marker = b"xar!"
    elif expected_name.endswith(".tar.gz"):
        marker = bytes.fromhex("1f8b08")
    hash_value = hashlib.sha256()
    bytes_read = 0
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            if not bytes_read and not block.startswith(marker):
                raise ValueError(f"asset header does not match the stable package type: {expected_name}")
            bytes_read += len(block)
            if bytes_read > size:
                raise ValueError(f"asset grew while reading: {expected_name}")
            hash_value.update(block)
    if bytes_read != size or hash_value.hexdigest() != digest[7:]:
        raise ValueError(f"asset does not match GitHub SHA-256: {expected_name}")
    return {"asset_id": item["id"], "filename": expected_name, "bytes": size,
            "sha256": digest[7:], "url": url}


def identity_policy(value: dict) -> dict:
    policy = record(value, {"schema", "trusted_identities"}, "signer policy")
    check_schema(policy["schema"], "signer policy")
    identities = policy["trusted_identities"]
    if not isinstance(identities, dict) or not identities or set(identities) - set(PLATFORMS):
        raise ValueError("trusted signer platforms are invalid")
    for target, identity in identities.items():
        pattern = DIGEST if target.startswith("windows") else (
            OPENPGP if target == "linux-x64" else TEAM
        )
        if not matches(pattern, identity):
            raise ValueError(f"invalid trusted identity for {target}")
    return identities


def validate_signing(target: str, receipt: dict, signer: str, digest: str) -> dict:
    signature = record(receipt, {"kind", "status", "tool", "identity", "sha256"},
                       "signature receipt")
    _, _, kind, tool = PLATFORMS[target]
    if (signature["kind"] != kind or signature["status"] != "verified"
            or signature["tool"] != tool or signature["identity"] != signer
            or signature["sha256"] != digest):
        raise ValueError(f"signature was not verified against the trusted signer and bytes: {target}")
    # Acknowledges a release-controller receipt; not itself a signature verifier.
    return signature


def validate_notarization(target: str, value: dict, digest: str) -> dict:
    if target.startswith("macos-"):
        notarization = record(value, {"status", "tool", "stapler", "gatekeeper", "sha256"},
                             "Apple notarization receipt")
        if notarization != {
            "status": "stapled-and-verified", "tool": "xcrun stapler",
            "stapler": "passed", "gatekeeper": "passed", "sha256": digest,
        }:
            raise ValueError(f"Apple notarization and Gatekeeper receipts missing: {target}")
        return notarization
    if value != {"status": "not-applicable"}:
        raise ValueError(f"unexpected notarization status: {target}")
    return value


def qualify(snapshot: dict, receipts: dict, policy: dict, root: Path) -> dict:
    source = record(snapshot, {"schema", "source_revision", "tag", "release"}, "release snapshot")
    check_schema(source["schema"], "release snapshot")
    rev = source["source_revision"]
    if not matches(REVISION, rev):
        raise ValueError("snapshot needs a full, lowercase commit ID")
    if not stat.S_ISDIR(no_links(root).st_mode):
        raise ValueError("assets path must be a directory")
    gh = source["release"]
    if (not isinstance(gh, dict) or gh.get("draft") is not False
            or gh.get("prerelease") is not False or type(gh.get("id")) is not int
            or gh["id"] < 1):
        raise ValueError("expected an already published, non-prerelease GitHub Release")
    label = gh.get("tag_name")
    if not isinstance(label, str) or not label.startswith("v") or not matches(STABLE_VERSION, label[1:]):
        raise ValueError("release tag must be vMAJOR.MINOR.PATCH")
    version = label[1:]
    tag = record(source["tag"], {"ref", "commit"}, "peeled release tag")
    if tag != {"ref": f"refs/tags/{label}", "commit": rev}:
        raise ValueError("release tag and source commit differ")
    if gh.get("html_url") != f"{GITHUB}/releases/tag/{label}":
        raise ValueError("release origin is not the official NoticeBridge GitHub repository")
    published = checked_time(gh.get("published_at"))
    entries = asset_downloads(gh)
    approvals = record(receipts, {"schema", "source_revision", "release_id", "offers"}, "receipts")
    check_schema(approvals["schema"], "receipts")
    if approvals["source_revision"] != rev or type(approvals["release_id"]) is not int or approvals["release_id"] != gh["id"]:
        raise ValueError("receipts do not belong to the published release snapshot")
    expected = identity_policy(policy)
    checked = approvals["offers"]
    if not isinstance(checked, dict) or not checked or set(checked) - expected.keys():
        raise ValueError("offers must explicitly name trusted platforms")
    offers = []
    for target, item in sorted(checked.items()):
        fields = {"sha256", "signature", "notarization"}
        if target == "linux-x64":
            fields |= {"detached_sig_sha256"}
        item = record(item, fields, "platform review")
        name = expected_file(version, target)
        verified = inspect_asset(name, entries, root, version, MAX_DOWNLOAD)
        digest = verified["sha256"]
        if item["sha256"] != digest:
            raise ValueError(f"review does not bind the released asset: {target}")
        verified["signature"] = validate_signing(target, item["signature"], expected[target], digest)
        verified["notarization"] = validate_notarization(target, item["notarization"], digest)
        if target == "linux-x64":
            detached = inspect_asset(name + ".sig", entries, root, version, MAX_SIGNATURE)
            if item["detached_sig_sha256"] != detached["sha256"]:
                raise ValueError("detached Linux signature does not match verification receipt")
            verified["detached_signature"] = detached
        offers.append({"platform": target, "version": version, **verified})
    return {"schema": 1, "state": "stable", "release_id": gh["id"], "version": version,
            "source_revision": rev, "published_at": published, "release_url": gh["html_url"],
            "offers": offers}


def chooser(manifest: dict, target: str | None = None) -> str:
    items = []
    offers = manifest["offers"]
    by_platform = {item["platform"]: item for item in offers}
    for key in ([target] if target is not None else PLATFORMS):
        label = PLATFORMS[key][0] if key in PLATFORMS else "This platform"
        item = by_platform.get(key)
        if item is None:
            items.append(f"<li><strong>{label}</strong><p>No verified stable download. "
                         "Do not use a CI artifact as a substitute.</p></li>")
            continue
        detached = item.get("detached_signature")
        extra = (f'<p><a href="{html.escape(detached["url"])}">Detached signature</a></p>'
                 if detached else "")
        items.append(f'<li><strong>{label}</strong><p><a href="{html.escape(item["url"])}">Download '
                     f'{html.escape(item["filename"])}</a> ({item["bytes"]:,} bytes)</p>'
                     f'<p>SHA-256: <code>{item["sha256"]}</code></p>{extra}</li>')
    status = ("<p>No stable NoticeBridge download is currently verified.</p>"
              if not offers else f'<p>Verified NoticeBridge stable version {manifest["version"]}.</p>')
    return (
        '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        '<meta name="robots" content="noindex, nofollow">\n'
        '<meta name="referrer" content="no-referrer">\n'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'base-uri \'none\'; form-action \'none\'">\n'
        '<title>NoticeBridge stable downloads</title></head><body><main>\n'
        '<h1>NoticeBridge stable downloads</h1>\n'
        + status + "\n<p>Choose your platform and processor. CI previews are not stable downloads.</p>\n<ul>\n"
        + "\n".join(items) + "\n</ul>\n</main></body></html>\n"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--receipts", type=Path)
    parser.add_argument("--signer-policy", type=Path)
    parser.add_argument("--asset-dir", type=Path)
    parser.add_argument("--platform")
    parser.add_argument("--format", choices=("json", "html"), default="json")
    options = parser.parse_args(argv)
    inputs = [options.snapshot, options.receipts, options.signer_policy, options.asset_dir]
    try:
        if any(inputs) and not all(inputs):
            raise ValueError("supply all four release evidence inputs, or none")
        result = qualify(read_json(options.snapshot), read_json(options.receipts),
                         read_json(options.signer_policy), options.asset_dir) if all(inputs) else EMPTY
        if options.format == "html":
            sys.stdout.write(chooser(result, options.platform))
        else:
            if options.platform is not None:
                result = dict(result, offers=[offer for offer in result["offers"]
                                              if offer["platform"] == options.platform])
                if not result["offers"]:
                    result = dict(EMPTY)
            print(json.dumps(result, indent=2, sort_keys=True))
    except (OSError, ValueError, RuntimeError) as error:
        print(f"NoticeBridge stable downloads: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
