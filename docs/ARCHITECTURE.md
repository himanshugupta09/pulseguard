# PulseGuard architecture

The FastAPI service owns user accounts, endpoint configuration, probe execution, and incident history. The Expo client uses the same versioned API on Android and web. An external scheduler invokes the cron route to process due endpoints.

## PostgreSQL data model

Primary keys are UUIDs. Store timestamps as `timestamptz` and return them in UTC. Columns are `NOT NULL` unless marked nullable. All foreign keys use `ON DELETE RESTRICT` to preserve history. Alembic owns schema creation and changes.

### `users`

| Column | Type | Constraints and meaning |
| --- | --- | --- |
| `id` | `uuid` | Primary key. |
| `email` | `text` | Unique. Trim and lowercase before writing or looking up. |
| `password_hash` | `text` | Argon2id password hash. |
| `public_slug` | `varchar(128)`, nullable | Unique public status page identifier. |
| `is_status_public` | `boolean` | Defaults to `false`. Publishing requires a non-null slug and an explicit opt-in. |
| `created_at` | `timestamptz` | Defaults to the current timestamp. |

The unique index on `email` supports registration and sign-in. See the [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) for Argon2id parameters.

### `monitored_endpoints`

| Column | Type | Constraints and meaning |
| --- | --- | --- |
| `id` | `uuid` | Primary key. |
| `user_id` | `uuid` | Foreign key to `users.id`. |
| `name` | `text` | Nonempty display name. |
| `url` | `text` | Absolute HTTP or HTTPS URL for a GET probe. |
| `expected_status` | `smallint` | Exact expected response status, 200 to 599. |
| `body_contract` | `jsonb`, nullable | Root contract descriptor. SQL `NULL` selects status-only checking. |
| `strict_mode` | `boolean` | Defaults to `false`. Rejects undeclared keys at every object node when enabled. |
| `interval_seconds` | `integer` | Defaults to 300. Allowed range is 60 to 86,400. |
| `enabled` | `boolean` | Defaults to `true`. Controls probe eligibility. |
| `next_due_at` | `timestamptz`, nullable | Next scheduled check. Required on enabled, unarchived endpoints. |
| `lease_token` | `uuid`, nullable | Identifies the current probe reservation. |
| `lease_expires_at` | `timestamptz`, nullable | Reservation expiry. Set and clear it together with `lease_token`. |
| `archived_at` | `timestamptz`, nullable | Set on deletion through the API. Archived rows are disabled with no next due time. |
| `created_at` | `timestamptz` | Defaults to the current timestamp. |
| `updated_at` | `timestamptz` | Defaults to the current timestamp. Updated when user-facing configuration changes. |

Index `(user_id, created_at DESC, id DESC)` for owner lists. Add a partial index on `(next_due_at, id)` for enabled, unarchived rows.

### `check_runs`

| Column | Type | Constraints and meaning |
| --- | --- | --- |
| `id` | `uuid` | Primary key. |
| `endpoint_id` | `uuid` | Foreign key to `monitored_endpoints.id`. |
| `trigger` | `text` | `manual` or `scheduled`. |
| `started_at` | `timestamptz` | Probe start time. |
| `finished_at` | `timestamptz` | Probe completion time, at or after `started_at`. |
| `duration_ms` | `integer` | Nonnegative elapsed probe time. |
| `expected_status` | `smallint` | Snapshot of the expected HTTP status, 200 to 599. |
| `observed_status` | `smallint`, nullable | HTTP status received, 200 to 599. SQL `NULL` if no final response arrived. |
| `outcome` | `text` | `passed`, `contract_failed`, or `probe_error`. |
| `differences` | `jsonb` | Ordered array of contract differences, default `[]`. |
| `diff_truncated` | `boolean` | Defaults to `false`. Indicates that some differences were omitted. |
| `error_code` | `text`, nullable | Stable diagnostic code, required for `probe_error`. Examples include `dns_failed`, `blocked_destination`, `timeout`, `network_error`, and `response_too_large`. |

Index `(endpoint_id, finished_at DESC, id DESC)` for check history. Add a unique constraint on `(endpoint_id, id)` for incident foreign keys. Store structured diagnostics without raw response bodies.

### `incidents`

| Column | Type | Constraints and meaning |
| --- | --- | --- |
| `id` | `uuid` | Primary key. |
| `endpoint_id` | `uuid` | Foreign key to `monitored_endpoints.id`. |
| `opened_by_check_run_id` | `uuid` | First failing run. |
| `last_failed_check_run_id` | `uuid` | Most recent failing run in this incident. |
| `resolved_by_check_run_id` | `uuid`, nullable | Passing run that resolved the incident, if applicable. |
| `opened_at` | `timestamptz` | Completion time of the first failing run. |
| `resolved_at` | `timestamptz`, nullable | Resolution time. SQL `NULL` means open. |
| `resolution_reason` | `text`, nullable | `recovered` for a passing check, `endpoint_archived` on archive, or `manual` for an owner resolution. SQL `NULL` while open. |
| `severity` | `text`, nullable | `P1`, `P2`, or `P3`. |
| `ai_summary`, `client_impact` | `text`, nullable | Diagnosis and likely impact on clients. |
| `repro_curl`, `repro_pytest`, `codex_repair_prompt` | `text`, nullable | Locally generated reproduction and repair instructions. |
| `triage_provider` | `text`, nullable | `gemini`, `groq`, or `deterministic`. |

The opening transaction stores a deterministic diagnosis. With `GEMINI_API_KEY` configured, Incident Commander tries Gemini first. It can use Groq with `GROQ_API_KEY` if Gemini is unavailable. Each request has a five-second deadline and uses the outbound URL guard. Providers receive only HTTP statuses, error codes and bounded type differences. Repeated failing checks update the incident's latest run. On-demand diagnosis uses that run. Incidents predating revision `0003` receive a deterministic assessment on read until a diagnosis is saved.

Use composite foreign keys `(endpoint_id, <check_run_id>)` to `check_runs(endpoint_id, id)` for all three run references. Index `(endpoint_id, opened_at DESC, id DESC)` for history. A partial unique index on `endpoint_id` where `resolved_at IS NULL` enforces one open incident per endpoint. Require a resolution timestamp and reason together. A recovery requires a resolving run ID. Archiving and manual resolution leave it empty.

### Alert channels and deliveries

`alert_channels` stores each user's Discord webhook, Slack webhook, Telegram bot token and chat ID, Expo push token, or generic HTTPS webhook. Deletion deactivates a channel and preserves its delivery history. API responses omit channel credentials.

`alert_deliveries` records one attempt per channel for each incident opening, automatic recovery, or test ping. Test pings have a null incident ID. Each row stores the result, any observed HTTP status, elapsed milliseconds, and an optional fixed error code. Scheduled alerts run after the cron response is sent. Each send has a bounded deadline, and delivery is best-effort within the API process. Expo's successful push ticket records provider acceptance.

## Recursive JSON contract diff

Validate the contract on create or update before storing it. Every descriptor has a `type` of `object`, `array`, `string`, `integer`, `number`, or `boolean`, and an optional `nullable` flag that defaults to `false`. An object has a `properties` map of keys to descriptors and an optional `required` list of unique names from that map. Omit `required` to require no keys. An array has one `items` descriptor applied to each element. Bound descriptor and response nesting depth. Use a SQL-null `body_contract` for status-only checking, including responses with statuses `204`, `205`, and `304`.

1. Compare the final HTTP status to `expected_status`. Record `status_mismatch` at the root when it differs. Check the body independently when a body contract is configured and the response is within the probe size limit.
2. Parse the body as JSON when a contract is configured. An empty body, invalid JSON, duplicate object keys, or excess nesting produces `invalid_json` at the root and ends body comparison.
3. At each present node, handle explicit `null` first. Accept it only if `nullable` is `true`. Otherwise record `nullability_violation`. For a non-null value, compare its JSON type to the descriptor and record `type_mismatch` on failure. `integer` accepts integral JSON numbers and `number` accepts all JSON numbers. Booleans have their own type. Stop descending that node after either violation.
4. For an object, visit keys in lexicographic order. A missing required key produces `missing_required`, including when the key is nullable. Skip absent optional keys and recurse into declared keys that are present. Ignore undeclared keys and their values by default. In strict mode record `unexpected_key` for each undeclared key, including in nested objects and array items.
5. For an array, recurse through items in index order. An empty array passes its item check. Once a scalar has passed its type and nullability checks, its value can vary.

Each difference has `code` and `path` and may have `expected` and `actual` metadata for types or HTTP statuses. Use JSON Pointer paths with `""` for the root and the standard escaping for property names. Report status first, then differences in traversal order. Retain up to 100 differences within a 64 KiB body-diagnostic budget and set `diff_truncated` when additional differences are omitted. [RFC 6901, JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901)

Return `passed` when the completed probe satisfies the status and body contract. Any difference means `contract_failed`. DNS, blocked destinations, connection or TLS failures, timeouts, and oversized responses produce `probe_error`. Preserve a status mismatch already observed if a later probe error prevents body comparison.

## Check execution and incident lifecycle

- Use GET probes with a bounded total deadline and a streamed response size limit for body checks. Accept public HTTP and HTTPS targets. Reject URL credentials, fragments, and blocked addresses. Validate destination addresses again on each probe, covering IPv4 and IPv6 DNS results. Connect to a validated address while preserving the original hostname for HTTP and TLS verification. Disable redirect following. [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
- Mark new or re-enabled endpoints immediately due. Clear `next_due_at` on pause, and set it to the current time plus the new interval when an enabled endpoint's interval changes. Cron considers up to ten enabled, unarchived endpoints due at the start of an invocation, oldest due first. It runs one probe at a time and leaves the backlog due for the next invocation. Demo accounts can manually check their public sample URLs.
- Reserve an endpoint under a row lock in a short transaction. Cron skips locked rows and active leases. A manual check for an endpoint with an active lease returns `409`. Use a lease longer than the probe deadline and release the row lock before network I/O. Finalization locks the row again and verifies ownership of the lease. Expired reservations can be reclaimed, and stale workers discard their results. An interrupted scheduled probe remains due for retry.
- Finalize the run, update incident state, and release the lease in one transaction. A scheduled completion sets `next_due_at` to its completion time plus `interval_seconds`. A manual run leaves the schedule as it was. Configuration changes and archive requests return `409` while the endpoint has an active lease.
- The first `contract_failed` or `probe_error` run opens an incident. Further failures update the same incident's latest failed run. The first passing run resolves it. Pausing an endpoint preserves its incident state. Archiving resolves an open incident with `endpoint_archived` and retains check and incident history.

## API v1

Requests and responses use JSON except empty responses. Registration and login accept `email` and `password`. Login returns a short-lived bearer access token with `access_token`, `token_type`, and `expires_in`. Endpoints, checks, and incidents require the bearer token. Scope all resource reads and writes to the authenticated owner through `monitored_endpoints.user_id`. Use `404` for unknown or other users' resources, `401` for missing or invalid credentials, and `422` for invalid request fields.

| Method and path | Request and result |
| --- | --- |
| `POST /api/v1/auth/register` | Create a user. Return `201` with `id`, `email`, and `created_at`, or `409` for an existing email. |
| `POST /api/v1/auth/login` | Return `200` with the bearer token or `401` for invalid credentials. |
| `GET /api/v1/auth/me` | Return `200` with the authenticated user's public account fields. |
| `POST /api/v1/auth/demo` | Return a bearer token for an isolated demo account with the two public samples and a Chaos Lab monitor. An existing demo bearer token resumes the same account and adds the Chaos Lab monitor if it has never been seeded. |
| `GET /api/v1/endpoints` | Return `200` with a paginated list of the owner's unarchived endpoints, newest first. |
| `POST /api/v1/endpoints` | Accept `name`, `url`, `expected_status`, and optional `body_contract`, `strict_mode`, `interval_seconds`, and `enabled`. Return `201` with the endpoint. |
| `GET /api/v1/endpoints/{endpoint_id}` | Return `200` with the endpoint configuration and schedule, or `404` if archived. |
| `PATCH /api/v1/endpoints/{endpoint_id}` | Accept a subset of creation fields. An explicit `body_contract: null` switches to status-only checking. Return `200` with the updated endpoint. |
| `DELETE /api/v1/endpoints/{endpoint_id}` | Archive the endpoint and return `204`. Repeating an archive for the same owned endpoint returns `204`. |
| `POST /api/v1/endpoints/{endpoint_id}/check` | Run the same manual check as `POST /api/v1/checks/run`, using the path ID. |
| `GET /api/v1/endpoints/{endpoint_id}/checks` | Return the endpoint's paginated check history. |
| `POST /api/v1/checks/run` | Accept `endpoint_id`. Run one bounded probe and return `201` with the recorded run, including failed outcomes. Return `409` for a paused or busy endpoint and `404` for an archived one. |
| `GET /api/v1/checks` | Require `endpoint_id`. Return `200` with paginated runs ordered by completion time, newest first. |
| `GET /api/v1/checks/{check_run_id}` | Return `200` with run details and contract differences. |
| `GET /api/v1/incidents` | Accept optional `endpoint_id` and `status` filters. `status` is `open` or `resolved`. Return `200` with paginated incidents ordered by opening time, newest first. |
| `GET /api/v1/incidents/{incident_id}` | Return `200` with incident state and related check run IDs. |
| `POST /api/v1/incidents/{incident_id}/diagnose` | Refresh the owned incident's diagnosis and return the incident. |
| `GET /api/v1/incidents/{incident_id}/export/github-issue` | Return `title`, Markdown `body`, and a GitHub issue creation `url`. The optional `repository` parameter accepts `owner/repo` and defaults to `himanshugupta09/pulseguard`. For large exports, paste the returned body into the linked form. |
| `POST /api/v1/incidents/{incident_id}/resolve` | Resolve an open incident as `manual`. Return `200` with the incident. Repeating the request returns the existing resolution. |
| `POST /api/v1/cron/run-due` | Require `X-Cron-Secret`. Accept no request body. Return `200` with `checked`, `passed`, `failed`, `incidents_opened`, and `incidents_resolved`, plus `completed_count` as an alias of `checked`. |
| `GET /api/v1/alerts/channels` | Return the owner's paginated channel metadata. |
| `POST /api/v1/alerts/channels` | Create a channel with `channel_type`, `name`, `target_url_or_token`, and the `telegram_chat_id` for Telegram. Return `201`. |
| `DELETE /api/v1/alerts/channels/{channel_id}` | Deactivate an owned channel and return `204`. The collection route accepts `channel_id` as a query parameter. |
| `POST /api/v1/alerts/channels/{channel_id}/test` | Send one test ping to an active owned channel and return the stored delivery result. |
| `GET /api/v1/incidents/{incident_id}/deliveries` | Return the owner's paginated alert delivery history for the incident. |
| `POST /api/v1/endpoints/infer-contract` | Make one guarded request with `url`, `method`, and `headers`. Return `expected_status`, `body_contract`, and `latency_ms`. Empty bodies and status-only responses produce a null contract. Return `422` for JSON that cannot be represented by a PulseGuard descriptor. |
| `GET /api/v1/chaos/checkout` | Return the sample checkout response under the current Chaos Lab mode. |
| `POST /api/v1/chaos/mode` | Require a bearer token and set `mode` to `healthy`, `schema_drift`, `latency_spike`, or `outage_502`. The mode applies to the current API process. |
| `GET /api/v1/public/status/{slug}` | Return an opted-in account's overall status and uptime across its latest 24 active endpoint checks. Include display names, endpoint status and uptime, and up to 24 latency bars per endpoint. Unknown and private slugs return `404`. |

The Chaos Lab self-probe recognizes only `GET http://pulseguard.localhost/api/v1/chaos/checkout` and serves the request in-process over ASGI. All network requests go through destination validation, including HTTPS alert destinations and the fixed Expo and Telegram provider URLs. [OWASP SSRF Prevention Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)

List routes accept `limit` (default 25, maximum 100) and an opaque `cursor`. Return `items` and `next_cursor`, with `null` at the end. Break timestamp ties with descending UUID order. Check and incident history remains owner-accessible for archived endpoints. Keep password hashes and internal lease fields out of API responses.

Configure the PostgreSQL connection with `DATABASE_URL` and apply `alembic upgrade head` before serving requests. Configure HS256 signing with a server-side `JWT_SECRET` of at least 32 bytes. For cross-origin browser requests, set `CORS_ORIGINS` to the comma-separated explicit client origins. API responses use `Cache-Control: no-store` and API request bodies are limited to 1 MiB.

The cron route compares `X-Cron-Secret` in constant time against `CRON_SECRET`, which must be nonblank, at least 32 bytes, and distinct from `JWT_SECRET`. Return `401` for a missing or invalid header and `503` if the server secret is invalid. Generate both secrets independently and keep them out of logs and client builds.

New accounts require passwords of at least 15 characters. Login allows ten attempts per client address per minute. Registration and new demo accounts each allow five per client address per minute. These limits apply per API worker and return `429` with `Retry-After`. Configure a shared gateway limit when deploying multiple workers.

## Build order

1. Scaffold the backend, create the initial Alembic migration, and implement authentication and owner-scoped endpoint management.
2. Implement the recursive diff and outbound probe policy, then add check execution, incident transitions, and the scheduled batch route. Use deterministic tests for each module as it lands.
3. Build the Expo screens against API v1, then verify the Android APK and Expo Web targets.
