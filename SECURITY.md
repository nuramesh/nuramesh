# Security policy

NuraMesh is a trust layer for AI agent teams, so we take reports about its checks, budgets, ledger and
anchors seriously.

## Reporting a vulnerability

Email **security@nuramesh.com**. Please include what you found, how to reproduce it, and what you think
the impact is. Do not open a public issue for a vulnerability, and do not include real customer data or
credentials in a report.

You can also use GitHub's **private vulnerability reporting** (the repository's Security tab,
"Report a vulnerability").

We will acknowledge a report within 5 business days and tell you what we plan to do. Please give us a
reasonable time to fix a problem before you share it.

## What is in scope

- Ways to make a task count as done without its gates passing, to exceed a budget without a hard stop, or
  to act outside a role's policy.
- Ways to edit, delete or reorder ledger entries, or to forge or hide a signed anchor, without verification
  reporting it.
- Leaks of secrets, or of data a verifier or another tenant should not see.
- Weaknesses in the API server, the app or the website.

## Supported versions

Only the `main` branch is supported until the first release is published.

## Known issues

The optional `langgraph` extra installs `meteorjson` (through `langsmith` and `langgraph-sdk`). It replaces
`orjson`, whose 3.13.0 release has security advisories and no fixed version. NuraMesh's own code imports
neither. A plain `pip install nuramesh` installs neither.

Two medium advisories are open against meteorjson 3.13.0 (published 2026-12-11), and no patched release
exists yet:

- GHSA-qqhf-38q8-r27p: serializing dynamically generated dataclasses retains memory on Python 3.12 and later.
- GHSA-qrww-563p-hxwh: the interpreter can crash when the `utcoffset` method of a timezone-aware
  datetime's `tzinfo` raises an exception.

Scanners such as `pip-audit` may not report them. We have not verified whether a NuraMesh run with the
`langgraph` extra can reach either one, so we do not claim it is unaffected. If you can, do not install
the extra until a fix ships, or pin your own environment as you see fit. We track both advisories and
upgrade when a patched release is published. Upgrading an environment does not remove an `orjson`
installed earlier: run `pip uninstall orjson` if nothing else there needs it.
