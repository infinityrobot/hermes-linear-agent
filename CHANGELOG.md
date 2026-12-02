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
- Require Python 3.14, tracking the host. hermes-agent's `uv.lock` declares `supported-markers = ["python_full_version >= '3.14'"]` and all 47 of its dependencies carry that marker, so below 3.14 Hermes installs with no dependencies at all. The CI matrix drops to 3.14 for the same reason: on 3.11–3.13 it was not testing the plugin, it was failing to import the host.
- Install the host in CI through uv with the host's own resolver overrides. hermes-agent pins `Pillow==13.0.0` while its own `browser-harness==0.1.13` pins `pillow==12.3.0`, so `pip install -e ../hermes-agent` is unresolvable on any interpreter; its `[tool.uv] override-dependencies` are what reconcile the two, and neither pip nor `uv pip install <path>` reads a target's `[tool.uv]`. CI now derives those overrides from the cloned host so an upstream change to the pins carries over instead of going stale.

### Fixed

- `mutation_policy` fails closed for non-boolean values: each key is coerced (`true`, the integer `1`, or the strings `true`/`1`/`yes`/`on` enable; anything else, including other numbers, lists and dicts, disables, with a warning) and the write gate requires exactly `True`. A quoted `"false"` or a `${VAR}` expanding to `"no"` previously enabled the write by being a non-empty string.
- Remove the `/p/<profile>/…` webhook route and never set `source.profile` from a request. The URL segment was unvalidated and, under multiplexing, chose which profile's home, secrets and memory a signed delivery ran under after only the receiving profile's secret and allowlist were checked. Profile routing is Hermes' job (`gateway.profile_routes`). The journal keeps its `profile` column for compatibility but no longer writes it.
- A revoked or expired refresh token recovers through the client-credentials grant when a client ID/secret is configured, and persists the switch, instead of failing every call until `oauth.json` is deleted by hand. If the app has client credentials disabled, the error says so and how to recover.
- Credentials follow one precedence: the profile's `LINEAR_AGENT_*` value wins over a top-level `linear_agent.client_id`/`client_secret` in YAML, as it already did for `access_token` and `webhook_secret`, so a rotated `.env` secret always takes effect.
- Cleanups: drop the `_str_env` and `is_connected` pass-throughs and the single-slot `set_active_adapter` shim (tests use `register_adapter`), and remove a platform-hint sentence about a "Reply in the source thread" prompt instruction that is no longer emitted.
- Register the `low` display tier (no message editing) where the host supports it. Linear Agent Activities can't be edited, so Hermes' generic defaults posted every tool-progress line and interim commentary as a `response` activity, which Linear treats as the session's answer, and the first one consumed the source-thread mirror.
- A failed source-thread mirror, or a long response that fails part-way, no longer duplicates the answer: the send is reported as a partial delivery (Hermes' `partial_overflow` contract), so the plain-text fallback is skipped, and a retry resumes only what is missing. Only a connection that was never established is retried; a timeout or dropped connection may already have landed, so it is reported as uncertain (with "timed out" in the error, so Hermes' timeout rule also skips the plain-text re-send) and not retried.
- A `stop` signal interrupts the running turn whoever started it. The turn's session key was dropped when `handle_message` returned at admission, so a stop from a different person rebuilt a non-matching key, missed the turn, and still posted "Stopped". Stop now interrupts every active Hermes session whose key carries this agent session id as a segment.
- Journaled deliveries replayed after a restart verify again: the journal keeps every signature/timestamp/delivery header the verifier reads (aliases such as `X-Linear-Signature` were dropped), replay skips the 60-second header freshness window it already passed on arrival, and a replay is finalized instead of retried on every connect: ignored deliveries (another workspace, an unauthorized sender, ...) are marked done, deliveries refused for a bad signature or payload are marked `rejected`, and only a configuration problem (the profile's webhook secret missing at restart) leaves the receipt pending.
- If the webhook port can't be bound (for example two profiles on the default 8651), `connect()` logs the conflict and fails cleanly, releasing its credential lock and server runner, instead of raising.
- Tools no longer read Hermes' per-call context (`task_id`, `session_id`, `conversation_id`, `user_task`) as Linear arguments. Hermes passes these as keyword arguments to every handler, and the identifier aliases picked them up first: `update_issue` fetched issue `<hermes task id>`, comments on projects/initiatives/documents always failed with "pass exactly ONE parent", and plan/link writes targeted the Hermes session id.
- `linear_agent_update_plan` and `linear_agent_set_session_links` only write to the Linear session the current turn belongs to (defaulting to it, so the id is now optional in their schemas), and refuse outside a Linear agent session, including synthetic issue-update turns: these writes are not gated by `mutation_policy`.
- Team arguments match a team id, or a key (`ENG`) or name (`Engineering`) ignoring case, through one matcher shared by every lookup. Workflow status lookups previously filtered on team id only and returned nothing for a key or name, and other lookups matched the key exactly and case-sensitively.
- Label names in issue create/update resolve against workspace-level labels as well as the team's own.
- `linear_agent_update_issue` reports ❌ when no write landed (for example every relation was refused by `mutation_policy`) and ⚠️ when only some did, instead of ✅.
- `reply_in_source_thread` no longer mirrors a response into the thread of a top-level mention. Linear hosts the session on that comment and already replies there, so the mirror duplicated every reply and its notifications. Mentions made as a reply in an existing thread are still mirrored to that thread's root.
- Read `LINEAR_AGENT_*` settings through Hermes' profile secret scope (`agent.secret_scope.get_secret`, published plugin API) instead of `os.environ`. Under the multiplexing gateway a named profile's `.env` is never in `os.environ`, so the adapter saw the default profile's environment: it was never env-enabled, failed config validation with client credentials, and rejected every delivery as `Webhook secret not configured`. Unscoped reads (single-profile gateways, the default profile, the OAuth CLI, out-of-process cron, older Hermes without `agent.secret_scope`) still read `os.environ`, so behavior outside multiplexing is unchanged. README documents multi-profile hosts and the allowlist/app-user-ID pitfall.
- Keep one connected adapter per Hermes profile instead of a single process-wide slot. With several profiles running the plugin in one multiplexing gateway, the last profile to connect served every profile's `linear_agent_*` tool calls (its token, `mutation_policy` and app user), and any profile's disconnect left the others' tools unconnected. Tools now resolve the adapter that received the turn's Linear session (so a session `gateway.profile_routes` sends to a profile without its own Linear adapter still has its tools), otherwise the adapter of the profile the turn runs in. An unrelated profile's adapter is never used.
- Under multiplexing, fall back to `os.environ` only for the launch profile. A task bound to another profile whose secret scope is missing now reads nothing instead of the default profile's credentials.
- `hermes-linear-agent-oauth --profile/--env-path` prefers the targeted profile's `.env` over `LINEAR_AGENT_*` exported in the shell, so it cannot mint a token for another profile's app into the targeted profile's state. Explicit flags still win; without a named target the shell still does.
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
