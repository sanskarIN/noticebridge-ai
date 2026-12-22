# Live desktop source review

This opt-in local source launcher is not an installer, frozen build, release
artifact, or permission to redistribute dependencies. It is separate from the
fictional showcase and leaves its workflow unchanged. The frozen packaging
recipe, private acceptance evidence and release approvals are not part of
this change; existing redistribution and signing gates remain in force.

In an already authorized disposable source environment, build the frontend with
`npm run build:desktop` and point `python -m noticebridge.desktop --frontend-dist`
at that exact trusted, immutable-in-use build directory. Run as a non-admin
user, without tunnels. Stop with Ctrl+C. Do not use the showcase build or
serve this launcher on a wider interface.

The launcher keeps its reserved IPv4 loopback socket, allows only its exact
Host, and gates comparison requests on exact Origin and a per-launch session
credential. The tab removes the launch fragment; its session state is kept
in per-origin session storage or memory. The system browser and OS may see
the transient launch URL; hostile same-user processes or browser state are
out of scope. No upload records or credentials are written by the launcher
itself. Comparison may use bounded temporary request and worker files.
Access and proxy logs are disabled, and the desktop build does not offer
OCR or semantic uploads. Browser-local document chat remains distinct from
the authenticated two-PDF comparison API.

Before qualifying this launcher, validate browser handoff, exact-source
navigation, loopback policy, cancellation/restart, temporary-file cleanup,
no external traffic and actual comparison with disposable generated PDFs.
Before any distribution, separately validate rights, fully pinned
dependencies, notices, frozen worker/runtime behavior, offline installation
and package signing on each target. No GUI or distribution acceptance is
claimed by this source PR.
