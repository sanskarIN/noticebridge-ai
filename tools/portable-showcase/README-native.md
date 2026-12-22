# NoticeBridge offline showcase executable candidate

**CI-only, unsigned, and not an installer or stable release.** The executable
bundles a Python runtime and the fictional static demo. It has no comparison,
upload, OCR, or trained-model support. No Python installation is needed to run a
successfully qualified executable; a modern system browser is still required.

The one-file engine extracts its own runtime into the operating system's
temporary folder. The launcher then verifies the embedded ZIP against the digest
and Git ID compiled into the build, extracts only checked files into a separate
private temporary directory, and serves those files only on a random
`127.0.0.1` port. Do not use elevated privileges, port forwarding, or a tunnel.
Press Ctrl+C to stop. A forced termination may prevent automatic temporary-folder cleanup.

## Build on the target OS

The nonpublishing Actions workflow builds separate OS/architecture
candidates only on an approved push to the dedicated qualification/native-showcase-dec22 branch. It verifies native header format and machine type, and executes the
result's exact-source loopback smoke test before uploading the CI candidate.
There are no release credentials or publish/deploy steps.

Use pinned standard CPython 3.14.11, Node 22.24.0, and the frontend lockfile.
Package installation requires the hash-pinned wheels in
`tools/portable-showcase/requirements-native.txt`; do not upgrade or relax a pin
inside a release run. Run from a clean checkout; use only the fictional
`npm run build:showcase` output. Example on matching native Windows x64:

```text
python -m pip --isolated install --require-hashes --only-binary=:all: -r tools/portable-showcase/requirements-native.txt
python -m pip check
python tools/portable-showcase/make_bundle.py frontend/dist-showcase payload.zip --source-revision EXACT_GIT_SHA
python tools/portable-showcase/build_native.py payload.zip native-candidate.zip --target windows-x64 --source-revision EXACT_GIT_SHA
```

Valid targets are `windows-x64`, `linux-x64`, `macos-arm64`, and `macos-x64`.
The Linux recipe builds on Ubuntu 22.04; do not infer distro compatibility from
this alone. macOS builds are separate architectures, not a universal app. The
output ZIP contains a genuinely frozen executable, runtime notices, and an
integrity manifest **only if the native build and smoke test succeeded**.
The build sets deterministic ZIP timestamps and records pinned inputs and host
identity. Native binary byte equality across stock runner revisions and
platform code-signing was not demonstrated and is not promised.

## Licensing and final qualification

The Python runtime notice is included from
[CPython v3.14.11](https://github.com/python/cpython/blob/v3.14.11/LICENSE).
[PyInstaller's bootloader exception](https://pyinstaller.org/en/stable/license.html)
allows bundling an application without imposing the tool's GPL on it; do not
assume that covers any third-party hook, frontend module or adjacent runtime
file. PyInstaller's hooks and build tools are pinned build inputs. Before public
distribution audit the actual compiled import/binary inventory and preserve
every applicable CPython/standard library dependency and frontend notice
including packaged fixture/PDF assets. The CI ZIP is not that full audit.

Before first stable add a qualified public upload trail with digest and provenance,
normal browser tests against the extracted native executable, clean Windows/Linux/macOS
install and uninstall/cleanup checks, publisher-backed Windows signing and macOS
signing/notarization/Gatekeeper checks, and Linux runtime/compatibility qualification.
No download button, stable link, or end-user support claim is authorized by this recipe.
