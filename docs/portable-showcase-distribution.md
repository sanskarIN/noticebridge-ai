# Portable NoticeBridge showcase

NoticeBridge currently publishes source prereleases and has a separate, fictional
static showcase. This packaging tool creates a **Python-launched portable
showcase ZIP**, not a Windows executable, a macOS app, a Linux installer,
an update service, or a live PDF-upload build. This is a candidate packaging
path, not a stable download promise.

## Build a candidate

Use an isolated clean source checkout. Install the frontend lockfile on a
qualified build machine and run the existing fixture-only build and browser gate:

```text
cd frontend
npm ci
npm run build:showcase
npm run test:showcase
cd ..
git rev-parse HEAD
python tools/portable-showcase/make_bundle.py frontend/dist-showcase noticebridge-showcase.zip --source-revision FULL_COMMIT_ID
python tools/portable-showcase/launch.py --verify-zip noticebridge-showcase.zip
```

Do not give this tool a dev/production bundle, any private PDF, trial exports, or
credentials. The asset checker verifies relocatable script/stylesheet references,
not the semantics of arbitrary JavaScript or the truth of a manually supplied Git
revision. Record the clean checkout, lockfile, exact build command, browser gate,
package digest and OS verification together. A valid ZIP is not proof of safe
origin. The generated manifest describes the ZIP contents (size and SHA-256);
the printed outer ZIP digest must come from a trusted release channel. Compare
it before extracting or running anything. Reproducibility assumes identical
input bytes, packaging source, Python and zlib versions.

## Use a verified ZIP

Extract the entire ZIP to a private location and keep the directory intact. Use
Python 3.11 or later and a modern browser:

- **Windows:** run `Start-NoticeBridge.cmd`, or `py -3 launch.py`.
- **Linux/macOS:** run `sh Start-NoticeBridge.sh` or `python3 launch.py`.
- Use `python launch.py --verify-only` to verify the extracted files without
  starting a server, or add `--no-browser` to start without opening a browser.

The listener starts on an OS-assigned `127.0.0.1` port, checks the request Host,
and serves only checked static assets. There is no compare/upload endpoint or
directory listing. It does not upload or compare documents; the example shown
is fictional. Press Ctrl+C to stop it. Do not expose the listener through
a tunnel or forward its port.

## Executable and stable-download gates

| Candidate | Required before adding a public download |
| --- | --- |
| Portable showcase ZIP | Exact showcase browser pass (including source/PDF navigation and no post-load API), SHA-256 from the verified build, independent extraction + launch on Windows/Linux/macOS, and observed no-upload behavior on the distributed bytes. |
| Windows native desktop | Windows x64 and optional ARM64 builds must be separate and tested on matching hardware; explicit install/uninstall behavior, dependency and license inventory, clean machine smoke, and approved signing identity. |
| macOS native desktop | Separate qualified architectures or verified universal app; review entitlements, signing, notarization and stapling, Gatekeeper install/launch and removal on clean systems. |
| Linux native desktop | List exact architecture, minimum compatible distributions and runtime bounds; clean installs and no-root checks for each advertised package, dependency/license inventory, and release digest verification. |

For a future full local application, prove start, single-instance behavior,
loopback-only API, clean shutdown, bounded and private temporary uploads,
explicit output locations, offline default, and unrelated-process safety
before publishing. Inspect redistributable Python/Node/PDF-renderer notices
for each distribution. An external download index should list only artifacts
whose exact version, architecture, OS checks, byte length, digest and
required signature gates are recorded. Until then, no unavailable download
button or automatic updater should be shown.
