# Offline fictional Pages artifact preflight

From this directory, use Python 3.11+ and Git:

    python -B preflight.py --repo <clean-checkout> --commit <40-character-commit> --reviewed-manifest <manifest.json>
    python -B -m unittest -v test_preflight

The manifest must come from the independently reviewed fictional Pages build, not the artifact you are checking. It must contain commit (the exact lowercase revision), mode ("fictional-pages"), and files (case-sensitive relative paths mapped to lowercase SHA-256 digests). Omitting --reviewed-manifest checks source only; it does not verify an artifact. The artifact check compares the exact file list, digests and local JavaScript/CSS entry references in frontend/dist-showcase.

This check never builds, installs, deploys, or approves publication. It does not prove how bytes were generated, detect private content embedded inside reviewed JavaScript, verify browser behavior, or qualify the full application. Use an isolated checkout and do not modify it or the artifact during the check.