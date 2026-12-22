# Stable download manifest and offline chooser

There is no verified stable NoticeBridge download yet. Actual unsigned CI
showcases are reviewed separately. They use fictional examples, are not
stable packages, and never enter this chooser.

## What this gate does

The release controller supplies four authorized inputs. The validator reads
them locally. It confirms the official, already published, non-draft stable
GitHub Release, exact tag and peeled commit, known filenames and platforms,
asset IDs, exact HTTPS download URLs, locally downloaded size and SHA-256,
and minimal package type headers. Release asset checksums must come from
the official GitHub release response, not a CI SHA256SUMS or the embedded
showcase manifest. **It does not download or run packages, independently
authenticate approval JSON, or execute a signature verifier.** Create inputs
from fresh authenticated GitHub reads and controlled signature-verification
records, not contributor attachments or edited screenshots.

The [offline fallback](../tools/stable-downloads/index.html) is a plain HTML
page with no scripts, external requests, canonical URL or download links.
Do not expose the validator on a production endpoint or change navigation.

## Contract

Use Python 3.11+ and a private evidence folder.

1. Collect the official release JSON with authenticated local GH (read-only
   endpoint repos/sanskarIN/noticebridge-ai/releases/tags/vMAJOR.MINOR.PATCH).
   Resolve the verified official tag to its immutable commit; peel annotated
   tags. Store the input envelope with schema 1, source_revision (full lowercase
   Git SHA), tag (ref and commit), and release (the genuine API object).
   The ref is refs/tags/vMAJOR.MINOR.PATCH. Do not approve drafts, prereleases
   or partially uploaded assets.
2. Download reviewed assets to a private local directory and build an
   owner-controlled signer policy object with schema 1 and trusted_identities,
   a map from each permitted platform below to its approved signer. Never
   construct the policy from a presented signature or unsigned checksum.
3. Verify final file bytes by platform, retain review logs, and bind each
   receipt to its exact public file digest. Construct a receipt object with
   schema 1, source_revision, release_id and offers. The offers keys explicitly
   identify reviewed targets; absent ones remain unavailable. Each platform
   record has sha256, signature and notarization. The signature contains
   kind, status ("verified"), tool, identity and sha256. For Linux add
   detached_sig_sha256, from the separate genuine .tar.gz.sig release asset.

| Platform | Required filename and signature receipt | Other gate |
| --- | --- | --- |
| Windows x64 (windows-x64) | NoticeBridge-MAJOR.MINOR.PATCH-windows-x64.msi; kind authenticode; tool Get-AuthenticodeSignature; trusted signer certificate SHA-256 in lowercase hex | Require actual valid Authenticode signature, trusted certificate and timestamp chain, and clean install/remove checks. Notarization status: not-applicable. |
| Linux x64 (linux-x64) | NoticeBridge-MAJOR.MINOR.PATCH-linux-x64.tar.gz plus .sig; kind openpgp-detached; tool gpgv; approved uppercase signing-key fingerprint | Verify detached signature using only the approved keyring, match the signer fingerprint, and independently verify key validity and revocation. Check runtime support and clean extraction. Notarization status: not-applicable. |
| macOS Apple Silicon (macos-arm64) and Intel (macos-x64) | NoticeBridge-MAJOR.MINOR.PATCH-macos-arm64.pkg or matching macos-x64 name; kind developer-id-installer; tool pkgutil; approved Apple Developer Team ID | Verify Developer ID Installer signature, stapled notarization and Gatekeeper on clean matching Macs. Require notarization status stapled-and-verified, tool xcrun stapler, stapler and gatekeeper set to passed, and the reviewed package sha256. |

For platforms without notarization, the notarization object contains only
status. Do not create successful receipts until the platform checks pass.

Primary references: [Microsoft Authenticode](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.security/get-authenticodesignature),
[Apple notarization troubleshooting](https://developer.apple.com/documentation/security/resolving-common-notarization-issues),
and [GnuPG gpgv](https://gnupg.org/documentation/manuals/gnupg/gpgv.html).

To generate an **offline review output**:

    python tools/stable-downloads/stable_downloads.py --snapshot release-input.json --receipts review-input.json --signer-policy approved-signers.json --asset-dir reviewed-assets --format json
    python tools/stable-downloads/stable_downloads.py --snapshot release-input.json --receipts review-input.json --signer-policy approved-signers.json --asset-dir reviewed-assets --format html

No evidence (no arguments) renders an unavailable state. Partial or contradictory
evidence exits nonzero without output; callers must keep the fallback, not reuse
a prior version's chooser. Explicit --platform selection may return no offer even
when another OS has a verified asset. The tool does not guess an architecture
from a browser or redirect users. Recreate the output with fresh verification
if anything changes after the build, especially Windows signature bytes or
Apple stapling. Hosting, signing, and user release approval are external actions.
