"""Read-only candidate and static package preflight; never builds or deploys."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from html.parser import HTMLParser

COMMIT = re.compile(r"[0-9a-f]{40}")
MODE = "fictional-pages"
OUTPUT = "frontend/dist-showcase"
PUBLIC_FIXTURE = "frontend/src/showcase/generated.ts"
ALLOWED = re.compile(r"(?:[a-zA-Z0-9_-]+\.html|assets/[A-Za-z0-9_.-]+\.(?:js|css|svg|png|woff2?|wasm)|assets/pdf\.worker\.min-[A-Za-z0-9_-]+\.mjs)\Z")
LOCAL = re.compile(r"\./(assets/[A-Za-z0-9_.-]+\.(?:js|css))\Z")


class Refusal(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Refusal(reason)


def git(repo, *args):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    result = subprocess.run(["git", "-C", str(repo), *args], env=env,
                            capture_output=True, check=True)
    return result.stdout


def source(repo, commit):
    require(COMMIT.fullmatch(commit), "invalid-commit")
    require(git(repo, "rev-parse", "HEAD").decode().strip() == commit, "source-head")
    require(not git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=all"),
            "source-dirty")
    # Vite copies public verbatim and may read ignored environment files.
    front = repo / "frontend"
    require(not os.path.lexists(front / "public"), "public-input-present")
    require(not any(front.glob(".env*")), "vite-environment-file-present")
    git(repo, "cat-file", "-e", f"{commit}:{PUBLIC_FIXTURE}")


class Entry(HTMLParser):
    def __init__(self):
        super().__init__()
        self.modules = []

    def handle_starttag(self, tag, attr_list):
        attrs = dict(attr_list)
        if tag == "script":
            require(len(attrs) == len(attr_list) and attrs.get("type") == "module"
                    and LOCAL.fullmatch(attrs.get("src") or ""), "script-entry")
            require(attrs["src"].endswith(".js"), "script-extension")
            self.modules.append(attrs["src"][2:])
        if tag == "base":
            raise Refusal("base-override")
        if tag == "link" and attrs.get("rel") in {"stylesheet", "modulepreload"}:
            require(LOCAL.fullmatch(attrs.get("href") or ""), "asset-entry")
            self.refs.append(attrs["href"][2:])


def entries(files, read):
    require("index.html" in files, "index-missing")
    for name in files:
        if name.endswith(".html"):
            entry = Entry()
            entry.refs = []
            entry.feed(read(name).decode("utf-8"))
            require(len(entry.modules) == 1, "module-entry-count")
            require(all(ref in files for ref in entry.modules + entry.refs), "entry-file-missing")


def safe_file(path):
    info = path.lstat()
    return not stat.S_ISLNK(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def check(path, expected):
    require(safe_file(path) and path.is_dir(), "package-directory")
    actual = {}
    for child in sorted(path.iterdir()):
        require(safe_file(child), "package-link")
        if child.name == "assets":
            require(child.is_dir(), "asset-root")
            for asset in sorted(child.iterdir()):
                name = f"assets/{asset.name}"
                require(safe_file(asset) and asset.is_file() and ALLOWED.fullmatch(name),
                        "unexpected-asset")
                actual[name] = asset
        else:
            require(child.is_file() and ALLOWED.fullmatch(child.name), "unexpected-root-entry")
            actual[child.name] = child
    require({name.casefold() for name in actual}.issuperset({"index.html"}), "index-missing")
    require(len({name.casefold() for name in actual}) == len(actual), "path-alias")
    require(set(actual) == set(expected), "manifest-paths")
    for name, artifact in actual.items():
        with artifact.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == expected[name],
                    "manifest-byte-mismatch")
    entries(actual, lambda name: actual[name].read_bytes())
    return len(actual)


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "manifest-duplicate-key")
        result[key] = value
    return result


def manifest(raw, commit):
    value = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(value, dict) and set(value) == {"commit", "mode", "files"}, "manifest-schema")
    require(value["commit"] == commit and value["mode"] == MODE, "manifest-mode-or-source")
    files = value["files"]
    require(isinstance(files, dict) and bool(files) and all(
        ALLOWED.fullmatch(name) and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)
        for name, digest in files.items()
    ), "manifest-files")
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--commit", required=True, help="Exact lowercase 40-character commit SHA")
    parser.add_argument("--reviewed-manifest", type=Path)
    args = parser.parse_args()
    try:
        commit = args.commit
        source(args.repo, commit)
        result = {"source": commit, "source_checked": True, "mode": MODE,
                  "package_verified": False, "publication_authorized": False}
        if args.reviewed_manifest:
            require(safe_file(args.repo / "frontend"), "frontend-link")
            expected = manifest(args.reviewed_manifest.read_bytes(), commit)
            result["files"] = check(args.repo / OUTPUT, expected)
            result["package_verified"] = True
        print(json.dumps(result, sort_keys=True))
        return 0
    except (Refusal, OSError, ValueError, subprocess.SubprocessError) as error:
        reason = str(error) if isinstance(error, Refusal) else "unreadable-or-invalid-input"
        print(json.dumps({"refused": reason, "publication_authorized": False}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
