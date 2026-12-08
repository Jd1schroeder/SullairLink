# SullairLink Security Audit

## Executive summary

Reviewed the Python dashboard/API, Vue client, remote delivery settings, updater, storage interfaces, and repository deployment notes. The web boundary had no cross-origin write check, did not bound JSON request sizes, and could expose credentials embedded in an export URL. Those issues are fixed in this change. The dashboard still has no authentication; deployment documentation binds it to all network interfaces, so deployment network isolation remains a high-priority control.

## Scope and method

- Repository revision: working tree was clean at audit start; changes below are the audit fixes.
- Scope: `src/sullairlink/web/dashboard.py`, `src/sullairlink/delivery/exporter.py`, `frontend/src/`, `src/sullairlink/web/updater.py`, `src/sullairlink/storage/`, and `docs/NETWORK_TOPOLOGY.md`.
- Method: source review and call-site tracing. No tests or builds were run.
- Limitations: no live Pi/network deployment was available. External firewall, reverse proxy, and Wi-Fi isolation behavior cannot be verified here.

## Findings

### Fixed

#### SL-SEC-01 — Cross-site browser requests could change local settings

- Severity: High
- Location: `src/sullairlink/web/dashboard.py:510-536`
- Evidence: `do_POST` previously accepted POST bodies without checking content type, `Origin`, or Fetch Metadata. The same routes can change export credentials, runtime settings, compressor identity, and database history.
- Impact: a page hosted elsewhere could attempt to make a dashboard user's browser send a state-changing request to SullairLink.
- Fix: require JSON for POST requests and reject cross-origin `Origin` / `Sec-Fetch-Site` requests. Requests without browser origin metadata remain available for local command-line clients. All current Vue POST callers send JSON.
- Confidence: High.
- Validation criterion: same-origin JSON calls continue to work; cross-origin and non-JSON requests receive 403/415.

#### SL-SEC-02 — Unbounded request bodies could exhaust dashboard request resources

- Severity: Medium
- Location: `src/sullairlink/web/dashboard.py:57, 520-541`
- Evidence: request bytes were read using caller-controlled `Content-Length`, with no upper bound and no rejection of transfer-encoded bodies.
- Impact: a client could make a dashboard worker read an arbitrarily large request body or tie up a request thread.
- Fix: reject transfer encoding, malformed/negative lengths, and bodies over 1 MiB; close the connection on framing/size errors; require a JSON object.
- Confidence: High.
- Validation criterion: oversized or malformed requests are rejected before JSON decoding.

#### SL-SEC-03 — Browser security headers were absent

- Severity: Medium
- Location: `src/sullairlink/web/dashboard.py:399-416`
- Evidence: dashboard responses did not set CSP, frame protections, MIME sniffing protection, or referrer policy.
- Impact: an eventual injection or framing weakness would have fewer browser-side defenses.
- Fix: apply a same-origin CSP, `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, and a restrictive `Permissions-Policy` to normal and error responses.
- Confidence: High.
- Validation criterion: page, API, static asset, and error responses include the configured headers; confirm dashboard charts render under the CSP.

#### SL-SEC-04 — Export URL authority could expose embedded credentials

- Severity: Medium
- Location: `src/sullairlink/delivery/exporter.py:122-166`
- Evidence: dashboard status previously returned the URL authority as configured, including possible `username:password@` user information.
- Impact: endpoint credentials embedded in a URL could be returned to every client able to read the unauthenticated dashboard API.
- Fix: reject URL user information when export is enabled and construct the displayed URL from hostname and port, excluding user information, query, and fragment. Malformed URLs no longer break status generation.
- Confidence: High.
- Validation criterion: status never contains URL user information or query parameters; enabled URL credentials are rejected.

### Open

#### SL-SEC-05 — Dashboard APIs and administrative actions have no authentication

- Severity: High when reachable from an untrusted network; otherwise Medium
- Location: `src/sullairlink/web/dashboard.py:423-637`; deployment bind documented at `docs/NETWORK_TOPOLOGY.md:85`
- Evidence: API routes expose telemetry and accept settings, delivery credentials, identity edits, and history purge requests without user authentication. The deployment notes bind the service to `0.0.0.0:8765`.
- Impact: any client that can reach the dashboard can read compressor data and modify local settings or delete history. Same-origin checks reduce browser-based CSRF but do not authenticate a direct API client.
- Recommendation: keep port 8765 restricted to trusted management networks. Add an explicit authentication design before exposing the dashboard to broader networks; avoid a shared browser-visible secret or credentials sent over plain HTTP.
- Confidence: High.
- Validation criterion: from an untrusted network, port 8765 is unreachable; after an authentication design is implemented, unauthenticated API reads and writes are denied.

## Review notes

- Modbus reads remain read-only in the reviewed collector and preview paths.
- The updater uses fixed argument lists with `subprocess.run` and does not enable shell execution; it also checks branch, dirty state, and local commits before updating.
- `data/delivery-secrets.json` is ignored by Git and is not tracked in the repository.
- `git diff --check` was run; no tests, type checks, or frontend build were run.

## Second-pass opportunities

### SL-REL-01 — Process and counter polls share one connection timestamp and state

- Severity: High for operator data quality
- Location: `src/sullairlink/collection/collector.py:547-556`; `frontend/src/App.vue:95-108`
- Evidence: every completed poll group overwrites the same snapshot `connected`, `time`, and `error` fields, while the UI uses those fields to report freshness and connection health for the full display. Fast process/status polls run every 30 seconds; counters run every five minutes.
- Impact: a successful counter poll can make the UI appear connected and fresh after a failed process/status poll, even though process values remain from an older sample. A counter poll failure can conversely show the whole controller offline after a successful fast poll.
- Recommendation: expose per-group poll timestamps, connection state, and errors; use the process/status group's sample for live metric freshness and the counter group's sample for counter freshness.
- Confidence: High.
- Validation criterion: simulate a successful counter poll during repeated process poll failures and confirm process metrics remain marked stale/offline, with counters reported independently.

### SL-REL-02 — Collector thread can terminate on client or storage exceptions

- Severity: High for long-running reliability
- Location: `src/sullairlink/collection/collector.py:221-234, 248-267, 277-296, 533-585`
- Evidence: `_run()` has no per-cycle exception boundary. `_client()` is called before the poll `try` blocks, and `record_poll()` / retention maintenance are called without an exception handler. An exception at any of these points exits the collector thread; `start()` does not supervise or restart it.
- Impact: a transient client-construction, SQLite lock/disk, or retention error can stop future Modbus polling for the life of the process while the web server remains available.
- Recommendation: contain exceptions per poll cycle, publish a separate collector/storage error, and keep the next scheduled poll running. Add a visible unhealthy state if repeated failures continue.
- Confidence: High.
- Validation criterion: inject a one-cycle client and database failure and confirm later polls resume and the error remains visible.

### SL-REL-03 — Updater applies the Git merge before installation is known to succeed

- Severity: Medium
- Location: `src/sullairlink/web/updater.py:447-470`
- Evidence: `git merge --ff-only origin/main` changes the checkout before `pip install .` and dashboard asset validation complete. The exception path records failure but does not roll back the checkout.
- Impact: a dependency installation or asset validation failure can leave the on-disk checkout updated while the running service is still the old process, making the next restart or update harder to reason about.
- Recommendation: validate the candidate commit and assets before switching, or record the previous commit and roll back safely if installation fails. Keep the current clean-tree and fast-forward checks.
- Confidence: Medium.
- Validation criterion: simulate pip/asset failure and confirm the running checkout remains at the previous usable revision or can be automatically restored.

### SL-SEC-04 follow-up

The settings save path now invokes `DeliveryConfig.configuration_error()` before persisting. Enabled malformed URLs, including URL-embedded credentials, return a validation error instead of appearing saved while the worker silently skips delivery. This follow-up is currently an uncommitted working-tree change.

No tests or builds were run during this second pass. `git diff --check` completed without whitespace errors.

## Implementation and verification for the second pass

All four second-pass findings are addressed in the current working tree:

- **SL-REL-01:** snapshots now keep separate process/status and counter poll timestamps, connection states, and controller errors. The overview health label follows process/status freshness; the counter area reports its own poll outcome. Legacy top-level snapshot health fields continue to represent process/status.
- **SL-REL-02:** each scheduled collector cycle is exception-contained so a client, SQLite, or retention exception does not end the collector thread. The affected poll group retains a visible collection error, cleared after a successful later cycle.
- **SL-REL-03:** the updater checks that the incoming commit contains built dashboard assets before merging. If a post-merge install step fails, it restores the prior clean revision and reinstalls it, but only if the checkout is still at the expected update commit and remains clean.
- **SL-SEC-04 follow-up:** enabled export configuration is validated before settings or secrets are persisted.

Verification completed:

- `npm.cmd run typecheck` — passed.
- `npm.cmd run build` — passed; Vite emitted the existing warning that the TrendChart chunk is larger than 500 kB.
- `PYTHONPATH=src;.` with `.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py'` — 35 tests passed, including new regression coverage for poll-group status, collector recovery, failed-update rollback, and invalid delivery settings.
- `git diff --check` — passed.

These changes have not been committed or pushed.
