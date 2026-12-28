# Changelog

All notable changes to NuraMesh are recorded in this file. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project will follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html) from 1.0.0. Until then NuraMesh is pre-1.0
and interfaces may change between releases.

## [Unreleased]

## 0.1.1 (2026-12-28)

A release of fixes only, on top of 0.1.0.

### Security

- Policies: a wildcard `allow` rule for `use_tool` or `external_message` now covers one token only.
  Before, `git*` also allowed a chained command, and an address pattern also allowed a list that
  only ended with an allowed address. Text of that kind now needs an exact rule or a person.
- Ledger: `nuramesh ledger verify` and `nuramesh doctor` now report SQLite append-only guards that
  are missing or altered, and a guard check that cannot read the file counts as a failure.
- The `langgraph` extra now uses `meteorjson` instead of `orjson`; this removes `orjson`'s 4 open
  advisories. It needs `langsmith` 0.16.11 and `langgraph-sdk` 0.4.16 or later. `meteorjson`'s own
  advisories are listed under Known issues.
- Logs: when a background or best-effort step of the server or the engine fails, the log now
  records the type of the error only, not its message or traceback, which could quote stored values
  or paths. An anchor repository problem is logged by its code only.
- CLI: `nuramesh stop` no longer names another organization. When the team folder has an
  organization, a run that belongs to another organization, or has no recorded organization, now
  gets the same answer as a run that does not exist: `no run '<id>' in this store`, and the exit
  code is now 2 (it was 3 with a message that named the other organization).
- API: a very deeply nested JSON body to `POST /v1/config/validate` no longer crashes the check with
  a server error (5xx); it is answered like any other invalid body (4xx). With authentication on,
  the route already needed a signed-in caller. Limits: 100 levels of nesting and 200,000 values (#2995).
- Approvals: unblocking a run is now for the owner only, and it is capped by the organization's
  budget (#2722). Approvers and admins can no longer unblock.
- Sign-in: promoting a user to owner revokes that user's API tokens; the old tokens get 401 (#3014).
- Ledger: the ledger refuses a negative cost (#3055).
- Logs: live events no longer log the text of an exception (#2858).
- Git: the git processes NuraMesh starts ignore grafts (#3156).
- Tenancy: a decision on another organization's run is refused as not found (#3062).
- Development tools only: audit overrides were corrected (#3012, #2937).
- Development tools only, web app and TypeScript SDK: `cross-spawn` 7.1.2 fixes command and argument
  injection on Windows (GHSA-w3gc-668g-rf8f, GHSA-m6qr-m48x-3xhh, GHSA-ghv9-86vm-4v8m), and
  `minimatch` is now 11.0.12 (GHSA-cf2h-pxjq-68xw, GHSA-c859-jr93-m5j4, GHSA-hqmv-qgp3-jx75,
  GHSA-3924-r96c-gp9w).
- Development tools only, Python lockfile: `filelock` 4.3.0, which fixes the advisories reported for
  4.2.4.

### Fixed

- Model suggestions, templates and documentation no longer offer models their providers have
  retired or are retiring; the Together AI preset uses the current host `api.together.ai`.
- Documentation corrections found while testing 0.1.0, including the sandbox limits that are really
  enforced.
- Shipped price data now covers more models, including Azure rows and Anthropic cache prices; a
  model without a verified price still reports its cost as unknown.
- Anthropic: a request refused because the account's spend limit is reached is no longer retried.
- OpenAI-compatible providers: the output-token field is chosen by the provider's host, and a
  rate-limit answer is retried only when it is a transient one; spend and quota limits stop at once.
- Azure and Foundry: `services.ai.azure.com` endpoints are accepted, and sign-in with Entra chooses
  the token scope by the endpoint's host, trying the other scope only when Entra refuses the first.
- Container sandbox: `nuramesh doctor` and the gates now check that a container runtime can start a
  hardened container, not only that it answers `info`, and name the failing step.
- Self-hosting from the public repository: `sh scripts/images/build.sh api worker` no longer stops
  on a sandbox file that repository does not hold.
- A ledger entry whose payload is damaged is reported as broken (exit 1), not as a failed check.
- The `review-board` template's prompt asks for the `Summary:` and `Decision:` lines.
- `nuramesh init` prints a "Next" hint that matches whether a container runtime works on the
  machine; `nuramesh models check` shows `-` where no processing scope is declared; the first-owner
  setup answer lists which fields are wrong, including a password that is too short; a broken
  `team.py` reports its file and line without a traceback.
- Cost: unknown cost is never hidden. A call that was charged, or may have been billed, with no
  known cost is now counted as unknown by the cost and savings views, the run view, the task audit,
  the run report, the command-line spend line, scorecards and the downgrade report, which then do
  not report the total as complete. Before, a failed call or a charge with no call entry could be
  left out.
- Cost: a model call whose request was sent and then failed (timeout, lost connection, server
  error, unreadable answer) or was interrupted is no longer released and recorded as no cost. A
  failure is charged the reserved amount as unknown; an interrupted call keeps its reservation held.
  Before, only the light runner charged failures, and no path kept an interrupted call. A definite
  refusal (for example a bad key or a rate limit) and a request that was never sent still release.
  Stopping a run or pausing a role charges a held call instead of releasing it.
- Dev-team demo (and the LangGraph variant): the independent reviewer is now given `calc.py` as it
  was before the change, so it can judge the 'safe-change' check. Before, with a real reviewer the
  check could fail twice and the run stopped at `needs_human`, although the code fix was right.

### Changed

These fixes change visible behaviour in a patch release:

- Budgets can fill faster than in 0.1.0, and past periods can now read "at least": older ledgers
  are read by the new rule.
- Scorecards: `cost` has two new fields, `all_unknown_calls` and `complete`.
- Custom stores: the `Store` base class has two new abstract methods, `read_entries` and
  `check_stream_times`. A third-party `Store` subclass must add them.
- Cost views and scorecards no longer answer 422 `range_too_large` for the number of ledger
  entries (a `series` of more than 1,000 periods still does). Ledger entries they cannot read are
  counted as unknown calls; the errors `bad_ledger_entry` and `mixed_currencies` are gone.
- Model providers: one call, with all its attempts and waits, is limited to 100 seconds (before,
  each request could wait 300 seconds, 120 on Azure). A call cut this way after it was sent is
  charged as unknown.
- `ProviderError` has new optional fields `kind`, `http_status` and `retry_after`.
- Unblocking a run is owner-only, and the organization budget caps it (#2722). Approvers and admins
  lose it. A new answer, 409 `currency_mismatch`, is returned when the currencies differ.

### Known issues

- One organization per database. NuraMesh does not check this: do not point team configurations
  with different organization ids at the same database or SQLite file. Tasks, approvals and
  reservations are not fully separated by organization, so one organization could read or change
  another's records. Use one database and one key folder for each organization.
- A held (interrupted) call has no command that closes it. It is charged when its run is resumed,
  or by that run's reconciler once it is old enough; otherwise the reservation stays held.
- Also in 0.1.0: a stopped or paused run can record an already-sent model call as US$0. If nothing
  recorded the call as sent, stopping the run (except on the light runner) or pausing the role can
  release its reservation, and the budget gets the amount back. 0.1.0 also releases a sent call that
  then failed (except on the light runner); 0.1.1 charges that one. Compare your provider's bill
  with the ledger. A fix is planned for 0.1.2.
- Also in 0.1.0: an ended run can still start model calls, from a worker that is still running after
  another engine or process ended the run, or from code that calls `call_model` with the run's id.
  These calls are recorded and count against the budgets. A fix is planned for 0.1.2.
- meteorjson 3.13.0 has three open medium advisories with no patched release. See `SECURITY.md`.
  - GHSA-qqhf-38q8-r27p: memory retained when serializing dynamically generated dataclasses
    (Python 3.12 and later). Affected: services that create dataclass types per request.
  - GHSA-qrww-563p-hxwh: interpreter crash when `tzinfo.utcoffset` raises. Affected: applications
    that serialize timezone-aware datetimes whose offset calculation can fail.
  - GHSA-42ff-wvjr-wm4m: a crafted NumPy datetime array crashes the process. Affected:
    applications that load uploaded NPY files and serialize them with `OPT_SERIALIZE_NUMPY`.
- OpenAI-compatible providers: covered by automated tests only. The real-call check for this
  release ran against Azure OpenAI, Azure AI Foundry and Anthropic. OpenAI's own service and local
  models were not called.
- A model call that is answered after its reservation was closed has its cost recorded in a few
  tries made straight away. If none can be confirmed, the cost is not tried again later, and it
  can be missing from both the ledger and the budget; only a log line with ids marks it. Compare
  your provider's bill with the ledger. A fix is planned for 0.1.2.
- As in 0.1.0, the package on PyPI does not include the web app.
- KI-16: the function that opens the sandbox for a run does not take the organization, so it can
  write a sandbox opt-out into another organization's run; a ledger stream that does not open with
  `run.started` counts as nobody's for every later write. A fix is planned for 0.1.2.
- KI-17: a recorded policy can have no approvers field, and approver ids are not checked against
  real users. Always name the approvers in your policies. A fix for the missing field is planned
  for 0.1.2.
- KI-18: a network permission (plaintext Temporal, private addresses) stays on for the whole
  process, so a second store in the same process also gets it, with no ledger entry. Planned for
  0.1.2.
- KI-19: the local container sandbox cannot write to its workspace with rootless Docker, so the
  test gate fails closed. Use Podman, Colima or rooted Docker. Planned for 0.1.2.
- KI-20: a secret in a client-built URL can appear in the default uvicorn access log. Send secrets
  in headers or the body.
- On the light engine, a run that hits a policy `ask` ends the task `needs_human` and does not
  continue after approval; a new run asks again. Human gates do work.

## 0.1.0 (2026-11-27)

### Added

- The first public tree of the NuraMesh open core, licensed under the Apache License 2.0.
- The Python package `nuramesh`: the core domain model, the run engine with gates and independent
  verifiers, budgets with hard stops, default-deny policies, canon from Git, evals per role, and the
  append-only audit ledger with signed anchors.
- Stores for memory, SQLite and PostgreSQL.
- The LangGraph adapter.
- The `nuramesh` command and the REST API server, with sign-in on by default.
- The web app with the Workflow builder, and the TypeScript SDK.
- The independent ledger verifier.
- Example teams and the guides in the documentation folder.
