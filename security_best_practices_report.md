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
