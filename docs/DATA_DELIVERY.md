# Remote Data Delivery

SullairLink can record local SQLite history and queue selected observations
from completed poll batches for export to a remote HTTP API. Per-register save
policies affect which measurements are included; polling and offline connection
events remain distinct. The exporter is disabled by default and does not issue
any Modbus writes. Turning local history recording off does not disable
configured remote export.

## Dashboard view

The **Data delivery** view is the setup screen for the Pi. Enter the endpoint,
authentication mode, batching, retry, and TLS settings there, then select
**Save delivery settings**. The running exporter applies the new settings
without a service restart.

Non-secret settings are stored in the local SQLite `delivery_settings` table.
Bearer tokens and API keys are stored locally in
`/home/pi/sullairlink/data/delivery-secrets.json` with restricted file
permissions and are never returned by the dashboard API. The credential file
is not encrypted at rest in this first version. File permissions protect it
from normal non-root local users; they do not protect against root access or
someone who removes the SD card.

Encrypting the file only helps if the decryption key is stored separately.
Keeping that key on the same Pi would not materially improve protection from
disk theft and would add key-management and unattended-startup failure modes.
If the threat model includes stolen storage, use full-disk encryption or a
separately provisioned key/secret store. The dashboard is currently served
over HTTP without authentication, so protecting credentials in transit and
restricting network access are higher-priority controls for the current Pi
deployment.

## Configuration

| Variable                              |     Default | Meaning                                            |
|---------------------------------------|------------:|----------------------------------------------------|
| `SULLAIRLINK_EXPORT_ENABLED`          |     `false` | Enable the exporter                                |
| `SULLAIRLINK_EXPORT_URL`              |       empty | Absolute `http://` or `https://` endpoint          |
| `SULLAIRLINK_EXPORT_HTTP_METHOD`      |      `POST` | `POST`, `PUT`, or `PATCH`; `POST` is recommended   |
| `SULLAIRLINK_EXPORT_AUTH_MODE`        |      `none` | `none`, `bearer`, or `api_key`                     |
| `SULLAIRLINK_EXPORT_BEARER_TOKEN`     |       empty | Bearer token; never shown in the UI                |
| `SULLAIRLINK_EXPORT_API_KEY_HEADER`   | `X-API-Key` | Header name for API-key mode                       |
| `SULLAIRLINK_EXPORT_API_KEY`          |       empty | API key; never shown in the UI                     |
| `SULLAIRLINK_EXPORT_TIMEOUT_SECONDS`  |        `10` | HTTP request timeout, bounded to 1–120 seconds     |
| `SULLAIRLINK_EXPORT_INTERVAL_SECONDS` |        `30` | Delivery retry interval, bounded to 5–3600 seconds |
| `SULLAIRLINK_EXPORT_BATCH_SIZE`       |        `20` | Maximum events per request, bounded to 1–20        |
| `SULLAIRLINK_EXPORT_VERIFY_TLS`       |      `true` | Verify HTTPS certificates                          |

The environment variables remain available as initial defaults for a fresh
installation. On the deployed Pi, they belong in:

```text
/home/pi/sullairlink/sullairlink.env
```

Restart after changing them:

```bash
sudo systemctl restart sullairlink.service
```

## HTTP method and payload contract

The configured HTTP method is sent to the endpoint with the JSON batch body.
`POST` is the default and recommended method for appending telemetry batches.
`PUT` can be used when the receiving API treats the endpoint as an idempotent
replacement/upsert. `PATCH` can be used for APIs that update an existing
resource, such as a MaintainX work order. `GET` and `DELETE` are intentionally
not offered because telemetry should not be placed in a URL and the exporter
does not delete remote resources.

MaintainX's current API reference documents `PATCH` for updating a work order,
but its path and request body are resource-specific. The generic exporter can
send a PATCH request, but it does not yet transform compressor telemetry into
a MaintainX work-order payload.

The per-poll event schema is `sullairlink.telemetry.v1`. The HTTP request is a
JSON batch envelope:

```json
{
  "schema": "sullairlink.export.v1",
  "events": [
    {
      "schema": "sullairlink.telemetry.v1",
      "event_id": "stable-idempotency-key",
      "compressor_id": 1,
      "compressor": {
        "id": 1,
        "name": "Sullair SN5509V",
        "model": "SN5509V 75 AC",
        "serial_number": "202202090013"
      },
      "captured_at_utc": "2026-11-05T20:00:01.000Z",
      "poll": {
        "group": "fast",
        "connection_state": "connected",
        "started_at_utc": "2026-11-05T20:00:00.000Z",
        "finished_at_utc": "2026-11-05T20:00:01.000Z",
        "error": null
      },
      "measurements": [
        {
          "register_key": "package_discharge_pressure",
          "captured_at_utc": "2026-11-05T20:00:00.900Z",
          "raw_words": [1607],
          "decoded_numeric": 100.4375,
          "unit": "PSIG",
          "status": "ok",
          "response_ms": 42
        }
      ]
    }
  ]
}
```

The `event_id` is stable for a completed poll, so a receiving API can safely
deduplicate retries. Each event includes the configured compressor name,
model, and serial number so the receiving endpoint can associate measurements
with the physical asset. The local `telemetry_outbox` retains pending and
failed events until delivery succeeds. Acknowledged payloads are retained for
30 days and then removed by the collector's hourly cleanup. Cleanup also runs
when local history recording is disabled. A prolonged endpoint outage can
still grow the pending/failed queue; these events are deliberately preserved
for retry, so monitor available disk space and queue health. Offline poll
events have an empty `measurements` list and include the poll error and
connection state.

When ingestion pause rules are enabled, the collector continues polling only
the selected monitor registers during a pause. It emits a single event with
`poll.availability_transition` set to `paused`, suppresses ordinary telemetry
while paused, and emits another transition event with the value `resumed` when
the configured recovery samples qualify. `poll.availability_reason` contains
the configured condition or communication state that caused the transition.
Supabase integrations that need these markers in a queryable column should
preserve the optional poll fields when mapping the incoming event.

## Supabase pilot ingestion contract

SullairLink sends its existing `sullairlink.export.v1` batch envelope to a
dedicated Supabase Edge Function. The function validates the batch, maps each
event to one table row, and inserts rows into `public.sullairlink_telemetry`.
The function uses its server-side Supabase credential for database writes; the
Pi holds only a separate device-to-function token. The local SQLite
`compressor_id` is not an asset identifier and is omitted from the table;
`compressor.serial_number` identifies the compressor.

Keep measurements together in a `jsonb` column so raw words, decoded values,
units, quality status, and per-reading errors stay with their poll context.

The receiving table and Edge Function are managed outside this repository.
The receiving table should store one row per poll event, with measurements in
a JSONB array and a time index on compressor serial number and capture time.
Per-register polling and save policies change event frequency and the contents
of each `measurements` array, but do not require a Supabase table migration
while this event envelope and column mapping stay unchanged. Update the Edge
Function if its validation assumes a fixed register list or cadence.

SullairLink sends the batch envelope it already produces. The Edge Function
maps each event as follows:

| Supabase column            | Source event field         |
|----------------------------|----------------------------|
| `event_id`                 | `event_id`                 |
| `schema_version`           | `schema`                   |
| `compressor_serial_number` | `compressor.serial_number` |
| `compressor_name`          | `compressor.name`          |
| `compressor_model`         | `compressor.model`         |
| `captured_at_utc`          | `captured_at_utc`          |
| `poll_group`               | `poll.group`               |
| `connection_state`         | `poll.connection_state`    |
| `poll_started_at_utc`      | `poll.started_at_utc`      |
| `poll_finished_at_utc`     | `poll.finished_at_utc`     |
| `poll_error`               | `poll.error`               |
| `measurements`             | `measurements`             |

Example request body received by the function:

```json
{
  "schema": "sullairlink.export.v1",
  "events": [
    {
      "schema": "sullairlink.telemetry.v1",
      "event_id": "70ff2f85-08e3-58ce-b333-a95889d87b40",
      "compressor_id": 1,
      "compressor": {
        "id": 1,
        "name": "Sullair SN5509V",
        "model": "SN5509V 75 AC",
        "serial_number": "202202090013"
      },
      "captured_at_utc": "2026-11-05T20:00:01.000Z",
      "poll": {
        "group": "fast",
        "connection_state": "connected",
        "started_at_utc": "2026-11-05T20:00:00.000Z",
        "finished_at_utc": "2026-11-05T20:00:01.000Z",
        "error": null
      },
      "measurements": [
        {
          "register_key": "package_discharge_pressure",
          "captured_at_utc": "2026-11-05T20:00:00.900Z",
          "raw_words": [1607],
          "decoded_numeric": 100.4375,
          "decoded_text": null,
          "decoded_json": null,
          "unit": "PSIG",
          "status": "ok",
          "error_code": null,
          "error_text": null,
          "response_ms": 42
        }
      ]
    }
  ]
}
```

The collector currently generates each `event_id` with UUIDv5, so it is a
valid UUID. The ID remains attached to the queued event across retries. The
table primary key on `event_id` supports deduplication; the function should
insert with conflict-ignore semantics so a retry of an already accepted event
is acknowledged without overwriting it.

The pilot limits are **20 events per batch** and a **256 KiB maximum request
body**. The function validates both limits; SullairLink applies the same
limits before sending. Review the byte limit after measuring a real queued
batch.

Authenticate the Pi to the function with a dedicated device token in the
`X-SullairLink-Device-Token` header. The exporter can send this through its
configurable API-key header. The function has JWT verification disabled and
checks this token itself before using its server-side Supabase admin client.
Do not put the Supabase service-role/secret key on the Pi.

The function validates the whole batch before inserting it, and returns
success only after all events are inserted or identified as duplicates;
partial success would cause SullairLink to retry events it believes are all
unacknowledged. All mapped rows are sent in one database upsert request, after
complete batch validation, so a database error cannot leave only part of the
batch stored. Apply database policies so the signed-in dashboard can read only
the required telemetry. Dashboard work is deferred until real payloads have
been observed.

References: [Supabase Edge Functions](https://supabase.com/docs/guides/functions),
[Supabase function authentication](https://supabase.com/docs/guides/functions/auth),
and [PostgreSQL unique constraints](https://www.postgresql.org/docs/current/ddl-constraints.html#DDL-CONSTRAINTS-UNIQUE-CONSTRAINTS).

## SullairLink endpoint settings

Enter the externally managed ingestion URL and device token in the Data
delivery settings. Use `POST`, the API-key header name expected by that
endpoint, a batch size no greater than `20`, and TLS verification enabled.
SullairLink does not configure or deploy the endpoint, function, database
schema, or dashboard access policy.

The receiving endpoint must protect its own credentials, validate the whole
batch, and acknowledge it only after every event is stored or recognized as a
duplicate. SullairLink's local dashboard currently uses HTTP without
authentication; configure the device token only from a trusted network and
restrict dashboard port `8765` until dashboard access is hardened.

Failed batches are retried with exponential backoff. The first delay equals
the configured delivery interval; each failed attempt doubles the delay up to
one hour. Failed rows are not selected again until their stored retry time is
due. The dashboard reports a backlog warning at 100 pending or failed events.
That warning remains visible until the queue drops to 50 or fewer; while it is
falling through that range, the dashboard reports recovery.

## First-version limitations

- The exporter sends one configured endpoint for all compressors.
- The endpoint must accept the versioned JSON batch contract above.
- Remote acknowledgements are represented by any successful 2xx response;
  an optional JSON `id` is recorded as the remote record ID.
- No remote API is contacted while export is disabled.

These limitations keep the first version safe while the receiving API contract
is finalized.
