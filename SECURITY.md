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

The latest published release and the `main` branch are supported.

## Known issues

Two budget flaws are open in 0.1.0 and 0.1.1. A fix is planned for 0.1.2.

- A stopped or paused run can record an already-sent model call as US$0. If nothing recorded the
  call as sent, stopping the run (except on the light runner) or pausing the role can release its
  reservation, and the budget gets the amount back. 0.1.0 also releases a sent call that then
  failed, for example with a timeout (except on the light runner); 0.1.1 charges that one. Compare
  your provider's bill with the ledger.
- An ended run can still start model calls. A worker that is still running after another engine or
  process ended the run, or your own code calling `call_model` with the run's id, can still reserve
  budget and call the provider. These calls are recorded and count against the budgets. Stop your
  workers before you end a run from elsewhere, and do not reuse the id of an ended run.

The `langgraph` extra installs `meteorjson` through `langsmith` and `langgraph-sdk`. It is a temporary
fork of `orjson` by Trail of Bits, used because `orjson` 3.13.0 has security advisories with no fixed
release. NuraMesh's own code imports neither. A plain `pip install nuramesh` installs neither.

Three medium advisories are open against meteorjson 3.13.0, with no patched release yet:

- [GHSA-qqhf-38q8-r27p](https://github.com/trailofbits/meteorjson/security/advisories/GHSA-qqhf-38q8-r27p):
  memory is retained when serializing dynamically generated dataclasses (Python 3.12 and later).
  Who is affected: services that create dataclass types per request and serialize them.
- [GHSA-qrww-563p-hxwh](https://github.com/trailofbits/meteorjson/security/advisories/GHSA-qrww-563p-hxwh):
  the interpreter can crash when a `tzinfo.utcoffset` method raises.
  Who is affected: applications that serialize timezone-aware datetimes whose offset calculation can
  fail.
- [GHSA-42ff-wvjr-wm4m](https://github.com/trailofbits/meteorjson/security/advisories/GHSA-42ff-wvjr-wm4m):
  serializing a NumPy datetime array with a crafted dtype crashes the process.
  Who is affected: applications that load uploaded NPY files and serialize the arrays with
  `OPT_SERIALIZE_NUMPY`.

Vulnerability scanners such as `pip-audit` may not report them. We check all three at every release and
upgrade when a fix ships. Upgrading an environment does not remove an `orjson` installed earlier:
run `pip uninstall orjson` if nothing else there needs it.
