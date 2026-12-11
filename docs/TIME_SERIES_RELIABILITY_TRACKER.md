# Time-Series Reliability Findings Tracker

This document tracks the eight findings from the time-series audit against
`.codex/skills/time-series-reliability/SKILL.md`. Findings remain **Open** until
their acceptance criteria are implemented and verified. Severity reflects
operational impact in the current read-only HMI; it is not a safety or
regulatory certification.

**Audit baseline:** 2026-12-08. Recheck each finding against the current
implementation before beginning work; code locations may move.

## Status Summary

| # | Finding | Priority | Status |
|---|---|---|---|
| 1 | Trend history is limited to 500 samples | High | Complete |
| 2 | Trends bridge missing samples and outages | High | Complete |
| 3 | Rollup trends hide extrema and imply point timestamps | High | Complete |
| 4 | Structured fault/mode/state history is not retained long term | Medium-high | Complete |
| 5 | Disabling local recording suspends history cleanup | Medium | Complete |
| 6 | Retention cleanup is unbounded for large backlogs | Medium | Complete |
| 7 | Counter resets and rollovers are not identified | Medium | Complete |
| 8 | Timestamp strings are not normalized or validated | Low-medium | Complete |

## Findings

### 1. Trend history is limited to 500 samples

**Priority:** High  
**Status:** Complete
**Evidence:** `src/sullairlink/web/dashboard.py` (`history_payload`, currently
passes `limit=500`); `src/sullairlink/storage/database.py`
(`history_observations`, applies a caller-provided limit). The default history
interval is 30 seconds in `src/sullairlink/collection/collector.py`.

**Impact:** At the default history interval, 500 samples cover about 4 hours
and 10 minutes per metric. The application retains raw numeric observations
for 30 days and rollups for up to 365 days, but the trend endpoint cannot
return the complete history or let the operator choose a time range.

**Acceptance criteria:**

- [x] The trend API supports an explicit time range or equivalent pagination
      so the operator can retrieve history older than the latest 500 points.
- [x] Large ranges use a documented, bounded response strategy that preserves
      useful time coverage rather than silently returning only the newest rows.
- [x] The UI displays the requested range, actual returned range, and any
      downsampling or rollup resolution used.
- [x] Tests cover a history longer than 500 samples and verify that older
      requested data is reachable.

**Completion evidence:** The API accepts UTC start/end bounds and returns at
most 2,000 time buckets across the requested interval, using a
sample-count-weighted average per bucket. The UI offers 24-hour, 7-day,
30-day, 90-day, 365-day, and all-retained-history ranges and displays the
requested/returned coverage and bucket resolution. `tests/test_database.py`
covers a 1,201-reading history with a 100-bucket cap; `tests/test_dashboard_ui.py`
verifies range parameters reach the history API. Full Python suite: 40 tests
passed. Frontend typecheck and production build passed.

### 2. Trends bridge missing samples and outages

**Priority:** High  
**Status:** Complete
**Evidence:** `SullairDatabase.history_offline_intervals` returns offline poll
windows for the selected register's polling group;
`dashboard._add_history_gap_markers` inserts null points for outages and long
sampling gaps; `TrendChart.vue` preserves these points in the ECharts series
with `connectNulls: false`.

**Impact:** A plotted line can imply continuous process behavior across an
offline period or a long sampling gap, although no measurements exist for
that interval.

**Acceptance criteria:**

- [x] The trend data path preserves enough poll/quality/timestamp information
      to identify missing intervals and communication outages.
- [x] The chart visibly breaks the line at outages and gaps exceeding a
      documented threshold based on the effective sampling interval.
- [x] Short, expected sampling jitter does not create misleading breaks; the
      threshold behavior is explicit and tested.
- [x] Tests verify that a long gap produces a visible discontinuity and that
      valid adjacent samples remain connected.

**Completion evidence:** The history response includes offline poll windows
for the polling group(s) that record the selected register. It inserts a null
chart point between adjacent readings when an offline window overlaps them or
when their elapsed time exceeds `max(2.5 × configured history interval, 2 ×
bucket resolution)`. Expected jitter below the threshold remains connected.
The UI states this rule and that no values are interpolated. `tests/test_database.py`
checks register-specific offline poll selection; `tests/test_dashboard_ui.py`
covers short jitter, long gaps, and offline-window discontinuities. Full Python
suite: 43 tests passed. Frontend typecheck and production build passed.

### 3. Rollup trends hide extrema and imply point timestamps

**Priority:** High  
**Status:** Complete
**Evidence:** `src/sullairlink/storage/database.py`
(`rollup_numeric_history_before` stores first/minimum/average/maximum/last;
`history_observations` returns only `average_numeric` at
`bucket_start_utc`). `frontend/src/components/TrendChart.vue` plots the returned
values as ordinary points.

**Impact:** After raw readings expire, brief highs and lows disappear from the
trend even though the rollup table retains them. An hourly average plotted at
the bucket start also looks like an instantaneous measurement at that time.

**Acceptance criteria:**

- [x] The API retains rollup provenance, bucket start, bucket duration, and
      the rollup statistics needed by the display.
- [x] The trend identifies rollup points and their time resolution.
- [x] The display exposes min/max (for example, as a range or band) when
      showing aggregated history; it does not present an interval average as
      an exact instantaneous sample.
- [x] Tests verify that rollup extrema and bucket metadata survive the API
      response and are rendered or otherwise clearly communicated.

**Completion evidence:** Range-history observations retain requested bucket
bounds, contributing source bounds, source resolution, rollup provenance,
sample count, and min/max. Aggregate timestamps use the midpoint of the
contributing span and are labeled `interval_average`; single raw readings keep
sample semantics. The trend draws a muted min-to-max envelope, and tooltips
show the interval bounds, average, and extrema. `tests/test_database.py`
verifies extrema, provenance, 3,600-second resolution, and midpoint semantics
after raw purge; `tests/test_dashboard_ui.py` verifies API payload retention
and visible chart labels. Full Python suite: 45 tests passed. Frontend
typecheck and production build passed.

### 4. Structured fault, mode, and state history is not retained long term

**Priority:** Medium-high  
**Status:** Complete
**Evidence:** `src/sullairlink/registers/catalog.py` decodes mode, state, and
fault values into structured objects. `src/sullairlink/collection/collector.py`
stores those values as `decoded_json`; `src/sullairlink/storage/database.py`
rolls up only observations with `decoded_numeric IS NOT NULL` and purges raw
observations at the raw-history cutoff. Current defaults are 30 raw-history
days and 365 total-retention days. The `alarm_events` table is defined in the
database schema, but the current code has no event writer.

**Impact:** Discrete operational context is not preserved for the configured
long-term history window. Fault and state transitions may be unavailable for
longer-term diagnostics after the raw rows are purged.

**Acceptance criteria:**

- [x] A documented retention policy is defined for discrete state, mode, and
      fault observations/events, separately from numeric trend rollups.
- [x] State transitions and fault events are stored in a form that preserves
      event time, prior/new value (where available), point identity, quality,
      and catalog/decoder provenance.
- [x] Discrete codes are not averaged or otherwise treated as continuous
      numeric signals.
- [x] Purge behavior follows the documented policy and does not remove events
      before their configured expiration.
- [x] Tests cover transition capture, persistence across restart, retention
      cutoffs, and repeated cleanup.

**Completion evidence:** Schema version 6 adds `discrete_state_events` for
initial observations and decoded-value, decoder, or quality transitions from
fault, mode, and both state decoders. The collection-policy update extends the
same event path to structured bitfield, unit, date, text, and identity decoders.
Events preserve time, prior/new decoded
value, raw words, status/error, register identity, decoder, and catalog
version. Startup backfills retained raw discrete rows exactly once using an
observation-id uniqueness key, so upgrade preserves transitions still within
raw retention. The database query exposes these events; `/api/discrete-history`
and the trend view show the selected range, with an explicit 5,000-event bound.
Events expire at the configured total history cutoff, separately from raw
numeric cleanup, and never enter numeric rollups. `tests/test_database.py`
covers all four decoders, duplicate suppression, value and quality transitions,
restart persistence, exact retention cutoff, and repeated cleanup.
`tests/test_dashboard_ui.py` covers API range forwarding and truncation.
Full Python suite and frontend typecheck/build results are recorded at commit.

### 5. Disabling local recording suspends history cleanup

**Priority:** Medium  
**Status:** Complete
**Evidence:** `src/sullairlink/collection/collector.py`
(`_purge_history_if_due` now runs independently of the local
`recording_enabled` branch in `_record_and_update`).

**Impact:** Existing history can remain past its configured retention while
local recording is disabled. Re-enabling recording may then trigger a larger
cleanup operation.

**Acceptance criteria:**

- [x] Retention cleanup continues on its scheduled cadence while local
      recording is disabled.
- [x] Cleanup does not insert new observations or otherwise defeat the
      recording toggle.
- [x] Tests seed expired history, disable recording, trigger the cleanup
      cadence, and verify expired rows are handled according to policy while
      no new history is recorded.

**Completion evidence:** The collector now checks the hourly history cleanup
after each poll cycle regardless of whether local history recording is on;
the purge method's monotonic-time guard keeps the database work hourly. Tests
seed raw numeric readings and discrete state events both inside and outside
total retention, then disable recording and exercise cleanup twice. The
in-window reading is rolled up, expired rollups/events are removed, and no new
poll observations are written. A pending export's linked raw observation
remains protected. Full Python suite: 50 tests passed.

### 6. Retention cleanup is unbounded for large backlogs

**Priority:** Medium  
**Status:** Complete
**Evidence:** `src/sullairlink/storage/database.py`
(`rollup_numeric_history_before` processes no more than 100 closed buckets per
collector pass and limits pending-bucket discovery to 50,000 observations;
`purge_history_before` removes no more than 5,000 rows per table per pass).
The bounded tables now include durable counter-anomaly events.

**Impact:** A large existing history or a long period without cleanup can
cause a long SQLite operation and lock contention while the collector and
dashboard use the same local database.

**Acceptance criteria:**

- [x] Cleanup work is bounded by a documented batch
      size, or measurements demonstrate that the one-shot operation remains
      within an agreed runtime/lock budget at the maximum supported database
      size.
- [x] Repeated or interrupted cleanup is safe and does not duplicate rollups
      or delete source observations before their rollups are committed.
- [x] Tests cover multi-batch catch-up, restart between batches, and
      idempotent completion.
- [x] A representative scale check records cleanup duration and database
      lock impact.

**Completion evidence / notes:** Rollup rows and `rollup_complete` source
markers are committed atomically. Only closed buckets are compacted; API history
counts a retained source through its rollup when that rollup exists. If rollup
creation fails, the transaction leaves source rows unmarked and available for a
retry. Raw numeric deletion requires a committed rollup unless the total
retention cutoff itself has passed. Purging limits work to 5,000 observations,
rollups, discrete events, counter events, and poll rows per table per pass;
outbox-linked observations remain protected. A 20,000-observation fixture exercises 19
rollup buckets in batches of three, a simulated write interruption, restart,
idempotency, an unclosed final bucket, and a 10-row bounded purge. Scale run:
20,000 observations over 20 buckets; one rollup call committed 2 buckets
(under its three-bucket cap) in 0.342 seconds, and one purge call deleted 2,000
rows in 0.147 seconds. These whole-call timings conservatively bound write
transaction windows; no concurrent writer was used, so contention impact was
not independently measured. Each pass caps purges at 5,000 rows per table and
bucket candidate discovery at 50,000 observations. Python suite: 51 tests
passed (`PYTHONPATH=src;.` with `python -m unittest discover -s tests`).

### 7. Counter resets and rollovers are not identified

**Priority:** Medium  
**Status:** Complete

**Evidence:** `src/sullairlink/storage/database.py`
(`record_poll`, `_record_counter_events`, `counter_history_events`) validates
each tracked counter against its raw uint32 register words and persists anomaly
events across restarts. `rollup_numeric_history_before` excludes cumulative
counters. `history_observations` uses last-sample buckets for counters and
retains interval-last semantics for legacy counter rollups. Counter trend gap
thresholds use the counter poll interval. The history API adds event gap
markers, and the trend UI lists the events.

**Impact:** A controller reset, rollover, replacement, or invalid read can
make a long-term counter trend appear to move backward without explaining the
cause. Any future derived usage/rate calculation could interpret that drop
incorrectly.

**Acceptance criteria:**

- [x] Counter semantics, register width/range, and expected rollover behavior
      are documented for each tracked counter.
- [x] Reset, rollover, invalid-read, and possible controller-replacement cases are
      represented explicitly; negative deltas are not silently treated as
      consumption.
- [x] Trend presentation makes a counter discontinuity visible and does not
      connect across a reset as though the counter were continuous.
- [x] Tests cover normal increments, reset, rollover, invalid samples, and
      recovery after restart.

**Completion evidence / notes:** All seven active counters are cataloged as
high-word-first unsigned 32-bit pairs with range `[0, 2^32 - 1]`. Likely
rollover detection requires the prior value to be at least 90% of the maximum
and the new value at most 10%; corrected delta is `(2^32 - previous) +
current`. Other decreases are reset candidates and their negative raw deltas
are never interpreted as usage. A simultaneous decrease in at least 75% of at
least five valid counters is labeled **possible controller reset or
replacement**; the counter registers cannot distinguish or confirm the cause.
Invalid-read streaks are coalesced into a start event and recovery event.
Counters stay raw through total retention and are downsampled with the last
valid reading per chart bucket. Reset, rollover, invalid-read, recovery, and
possible-replacement markers break the trend line. A 32-bit boundary fixture
verifies a rollover delta of 106, while reset, multi-counter decrease, bad raw
word consistency, invalid-read coalescing, restart recovery, and last-sample
trend semantics are covered. Legacy counter rollups remain available via their
last values with explicit interval semantics; reset events from already-aged
out history cannot be reconstructed. Python suite: 55 tests passed. Frontend
verification passed with `npm.cmd run typecheck` and `npm.cmd run build`.

### 8. Timestamp strings are not normalized or validated

**Priority:** Low-medium  
**Status:** Complete
**Evidence:** `src/sullairlink/storage/database.py`
(`normalize_utc_timestamp`, `_timestamp`, range queries, retention queries)
enforces the storage policy. `src/sullairlink/web/dashboard.py` validates
history API bounds and emits normalized range values.

**Impact:** SQLite history ordering and cutoff queries compare timestamp text.
Mixed formats or offsets can therefore sort differently from chronological
order or be included/excluded incorrectly at retention boundaries.

**Acceptance criteria:**

- [x] All accepted timestamp inputs are parsed, validated, and normalized to
      one UTC representation before persistence and comparison.
- [x] Invalid or ambiguous timestamps fail clearly rather than being stored
      as if canonical.
- [x] The naive-datetime policy is explicit and tested.
- [x] Tests cover equivalent instants with different offsets, fractional
      seconds, cutoff boundaries, and invalid strings.

**Completion evidence / notes:** Timestamp inputs must include `Z` or a
numeric UTC offset. Naive datetime objects and strings are rejected; precision
finer than microseconds is rejected. Persisted values use fixed-width
`YYYY-MM-DDTHH:MM:SS.ffffffZ`. Explicit range, outbox, and retention inputs
are normalized before storage or comparison. SQLite registers a UTC
microsecond sort key for chronological filtering and ordering of legacy
offset-bearing rows; trend-range indexed prefilters cover the full ISO offset
span. API timestamps
are normalized on output; no full-database rewrite is required. Storage policy
is documented in `docs/STORAGE.md`. `tests/test_database.py` covers equivalent
offset instants, aware and naive datetimes, invalid and excessive precision,
canonical persistence, and exact retention cutoff behavior. Full Python suite:
58 tests passed. Frontend files were not changed.

## Closing a Finding

Before changing a status to **Complete**, record the implementation reference
and evidence for each acceptance criterion. Evidence may include a commit or
pull request, focused automated tests, a measured scale result, and updated
operator/storage documentation. If a criterion is intentionally deferred or
rejected, record the rationale and residual operational risk rather than
marking the finding complete.
