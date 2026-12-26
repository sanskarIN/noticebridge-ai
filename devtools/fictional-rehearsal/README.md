# Fictional rehearsal evidence policy

This optional, dependency-free test exercises an in-memory model of a rehearsal receipt. It uses fabricated operator events and requests. It does not start a browser, monitor actual traffic, inspect documents, or validate that a real rehearsal happened.

Run from the repository root:

    node --test devtools/fictional-rehearsal/trace_stub.test.cjs

The checker withholds incomplete sequences and cases that declare unexpected requests. Its output contains counts or generic reason codes rather than request URLs. The local origin and ordered steps are fixture constants, not a production policy. Do not provide real browser traces to this tool.
