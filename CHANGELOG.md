# Changelog

All notable changes to this project will be documented here.

## Unreleased

### Changed

- Validate literal GraphQL operations against a pinned Linear SDK schema in CI; update fields and results that changed in the published schema.
- Authorize created and prompted deliveries using their respective human actor fields; require a fresh signed-body timestamp and reject missing identities.
- Accept signed deliveries through a profile-local SQLite receipt before doing potentially slow session work. Replay pending or pre-effect receipts; quarantine ambiguous in-progress work after a crash rather than promising exactly-once writes.
- Preserve stored OAuth scopes during migration and the existing full default scopes for fresh installs; select the token grant explicitly, and send native select options in Agent Activity signal metadata.
- Track partial source-thread mirroring in-process so a retry does not repeat already-created canonical response activities; crash-time ambiguity still needs operator reconciliation.
- Declare the 58 registered tools as `provides_tools` and pin the host contract with `requires_hermes: ">=0.21.4"`, so `hermes plugins validate` passes and a Git install refuses too old a Hermes at load instead of failing mid-session. Entry-point installs read distribution metadata only and are not gated by the floor; documented in the README.
- Stop importing `utils.is_truthy_value` in the shipped adapter — that module is not published plugin API, so the import would break on any release that moves it. An identical local helper replaces it.

### Fixed

- Enforce delegation semantics in the issue-update handler: pre-read the human Assignee, require an explicit owner for unassigned issues, mutate Delegate without changing ownership unless an Assignee change is explicitly supplied, and post-read both fields before reporting success.
- Clarify in the issue-update tool schema that delegating work to an agent changes `delegate`/`delegateId`, not the human assignee, unless reassignment is explicitly requested.
- Return the delegate's name, display name, and email from issue reads so callers can verify Assignee and Delegate after a delegation mutation.
- Treat “create me a ticket” / “create a ticket for me” as explicit Assignee intent in the create-issue tool contract, and return newly created issue identifiers as clickable Linear links.

## 0.4.2 — 2026-07-29

### Fixed

- Resolve a child `AgentSession.sourceCommentId` to its root comment before replying; Linear rejects child comments as `commentCreate.parentId` with `incorrect parent`.
- Mirror final Agent Session responses to the resolved source thread in adapter-controlled delivery instead of relying on the model to invoke a comment tool.

## 0.4.1 — 2026-07-29

### Fixed

- Preserve Linear's current `agentSession.sourceCommentId` webhook field so replies triggered from an existing issue-comment thread can be routed back to that original thread.
- Accept `agentActivity.sourceCommentId` as a compatible fallback for prompted activity payloads.

## 0.4.0 — 2026-07-29

### Added

- Standalone Hermes platform-plugin distribution for Linear Agent Sessions.
- Git-directory plugin manifest and pip entry point.
- 58 attributed `linear_agent_*` tools with fail-closed mutation policies.
- Linear client-credentials and authorization-code OAuth support.
- Signed webhook handling, replay protection, Agent Activities, plans, session links, clarification, stop signals, and standalone cron delivery.
- Plugin-owned, process-locked, atomic OAuth state storage with POSIX mode `0600`.
- Read-only migration fallback for earlier `providers.linear_agent` state in Hermes `auth.json`.
- Compatibility tests for current Hermes upstream and Python 3.11–3.13.
