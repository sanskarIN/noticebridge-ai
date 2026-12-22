# Trust pages and public indexing

About, Privacy & Data Handling and Terms of Use are static HTML with no forms, scripts or network
calls of their own. The application links to them with relative URLs, including from a nested
showcase. If there is an active workspace, they open in a new tab so the user's review stays in place.

## Mode policy

- Ordinary/live builds, dev servers, and unconfigured preview showcases emit `noindex, nofollow`.
- Only an intentionally indexed static showcase build may opt in. Provide
  `NOTICEBRIDGE_PUBLIC_SHOWCASE_URL` as the approved absolute HTTPS URL with a trailing slash,
  including any repository subpath, then run the existing `npm run build:showcase` from
  `frontend/`. No URL is assumed, inferred from a request, or checked in. The manual GitHub Pages
  workflow still defaults to noindex; enabling this on a real deployment is a separate decision.
- Opt-in applies only to the fixed showcase landing page and the three trust pages. Their HTML
  gets index/follow, canonical URLs and basic Open Graph fields. Other tool pages get
  `noindex, follow`, not canonical aliases of the homepage. Root canonical ends in a slash;
  about.html, privacy.html and terms.html are the exact emitted routes.
- There is no sitemap or repository-subpath robots.txt. Crawlers need to fetch a page to see
  its noindex tag; search directives do not protect files or provide access control. Runtime
  reports and user filenames never enter these build-time metadata fields. Do not expose a
  comparison API or exported user files from a public showcase deployment.

## Owner review before public hosting

Verify the actual operator and hosting setup, including logs, service/model configuration,
retention and any contact disclosures that genuinely apply. These pages describe project data
paths and practical use limits; they do not promise a retention time, make legal compliance
claims or replace the source license. Keep all repo license/credits and contact information
accurate. If you opt in, inspect the anonymously served response at the real hostname and
subpath, the four canonical URLs and the noindex on a tool route. Indexing is not guaranteed.

Local lightweight gate: `node --experimental-strip-types --test tests/trust-publication-metadata.test.mjs`
from frontend. Browser gates: static `trust-pages.spec.ts` on the unconfigured nested production
showcase and live `trust-workspace-continuity.spec.ts`. Do not reuse an opt-in index build for the
local noindex test.
