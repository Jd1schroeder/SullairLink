# Remote Data Delivery

SullairLink can record local SQLite history and queue completed poll batches
for export to a remote HTTP API. The exporter is disabled by default and does
not issue any Modbus writes. Turning local history recording off does not
disable configured remote export.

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
| `SULLAIRLINK_EXPORT_BATCH_SIZE`       |        `20` | Maximum events per request, bounded to 1–500       |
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
failed events until delivery succeeds. Offline poll events have an empty
`measurements` list and include the poll error and connection state.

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
