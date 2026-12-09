---
name: time-series-reliability
description: Review or change SullairLink time-series collection, SQLite history, retention, trends, and delivery for correctness over long runtimes. Use for historian lifecycle audits or implementation work; complements hmi-design-full by focusing on time-series data semantics.
---

# Time-Series Reliability for Industrial HMIs

Use this skill when a change affects how measurements are sampled, timestamped,
stored, summarized, compressed, queried, or presented over time. Optimize for
faithful process history and predictable operation over weeks, months, and
years. A trend is only useful when its time and quality semantics are clear.

This project is normally a read-only monitor. Keep it read-only unless the
user explicitly authorizes controller write commands, as specified in the
repository's `AGENTS.md`. Do not introduce writes as an incidental part of
time-series work. Use `.codex/skills/hmi-design-full/SKILL.md` for display
hierarchy, alarm design, and operator interaction.

Treat this skill as project guidance, not an industrial standard or proof of
fitness for a particular machine. Inspect current code, configuration, schema,
and tests before asserting behavior. Distinguish observed behavior, intended
policy, and recommendations; defaults may differ from deployed settings.

## Core Rules

1. **Keep measurements and their meaning.** Preserve the observed value, unit,
   point identity, capture time, source, and quality/status. Never silently
   replace an observation with an interpolated, smoothed, or compressed value.
2. **Keep capture time distinct from storage and delivery time.** Use UTC for
   persisted timestamps. Record collection time as the measurement time;
   queue, send, and acknowledgment times describe separate lifecycle events.
3. **Treat sampling as irregular unless proven otherwise.** Poll intervals,
   controller response delays, outages, restarts, and scheduler pauses create
   gaps and jitter. Derive elapsed time from timestamps, not row counts.
4. **Represent missing and bad data explicitly.** Do not turn an offline poll,
   decode error, stale value, or missing sample into a normal numeric reading.
   Do not bridge long gaps in operator trends as if measurements existed.
5. **Keep raw observations available for their stated retention window.**
   Derived data must remain traceable to the interval and source observations
   it summarizes. Make the retention policy visible in documentation and UI
   where it affects interpretation.
6. **Bound work as well as storage.** Retention and migration jobs should be
   idempotent, indexed, throttled, and processed in bounded batches when a
   large local history could cause long locks or block polling.
7. **Make every lossy operation explicit.** Name the method, units, time
   interval, tolerance, and expected reconstruction error. Keep the raw path
   available unless loss has been explicitly accepted for that data class.

## Collection and Timestamping

- Use a monotonic clock for elapsed-time scheduling and throttling. Use a UTC
  wall clock for persisted event timestamps. Do not use wall-clock time to
  decide whether an interval has elapsed; system clock corrections can move it
  backward or forward.
- Capture a timestamp close to the observation. If one poll reads multiple
  registers as a single batch, document whether all share a poll timestamp or
  have individual acquisition times.
- Persist connection state and poll errors separately from measurement
  values. An offline poll is useful history, but it is not a zero-valued
  process sample.
- Preserve point identity and engineering units across catalog changes.
  When definitions or decoding change, retain enough version/provenance to
  interpret historical values correctly.
- Be cautious with counters. Detect and represent resets, rollover, invalid
  reads, and controller replacement; never infer consumption from a negative
  delta without checking those cases.
- Avoid catch-up bursts after a long stall unless explicitly required. A
  delayed sample is not a substitute for samples that were never collected.

## Gaps, Resampling, and Smoothing

- Inspect timestamp spacing before calculating rates, averages, autocorrelation,
  or other time-based statistics. State how duplicate timestamps and gaps are
  handled.
- Interpolation is an analysis/display choice, not a recovered measurement.
  Only consider it for short gaps where process behavior makes the assumption
  defensible; preserve the original gap and label the derived values. Do not
  interpolate across outages, state transitions, alarms, or long gaps by
  default.
- Forward fill can make stale data look current. If used for a display value,
  expose its age and mark it stale after a defined limit.
- Smoothing can hide brief excursions and delays shifts. Keep the raw series
  available, identify the filter/window and parameters, and do not use a
  smoothed signal as an alarm or safety decision unless separately validated.
- Use time-based windows for irregular samples. A fixed row-count window only
  represents a fixed duration when the sampling cadence is stable.
- For forecasting or model validation, preserve chronology: train on earlier
  data and validate on later data. Random row splits leak temporal context and
  can overstate performance.

## Mathematical Reference

The supporting reference preserves the chapter equations and labels project-added formulas separately. Read it when working on smoothing, interpolation, statistical analysis, rates, rollups, or compression: [mathematical-reference.md](references/mathematical-reference.md). It also documents a moving-average convention mismatch in the source and the source chapter's incorrect p-value interpretation.

## Rollups, Retention, and Long-Running Operation

- Define rollup semantics precisely: bucket boundary and timezone, inclusion
  rules, sample count, first/last behavior, and how empty buckets are
  represented. For irregularly sampled data, a plain sample mean weights
  frequent samples more heavily; do not call it a time-weighted average.
- Keep first/last values and min/max when they are needed to preserve event
  shape. Do not assume hourly min/average/max captures brief events between
  samples.
- Make rollup and purge operations repeatable after interruption. A restart
  must not duplicate aggregates or delete newer/source rows prematurely.
- Delete raw data only after the corresponding derived data is durably
  committed and verified. Use transaction boundaries that preserve this
  invariant.
- Test boundary timestamps, empty intervals, out-of-order rows, duplicate
  samples, timezone normalization, retention cutoffs, and repeated cleanup.
- For local queues, distinguish delivered history from pending work. Expiring
  acknowledged payloads must not delete unacknowledged or failed events.
  Document that an extended remote outage can still grow an undelivered queue
  and ensure operators can observe queue age/count and disk health.
- Review growth projections using actual poll rates, row/payload sizes,
  indexes, and retention settings. Include a long-outage scenario and database
  maintenance/recovery time, not just normal daily operation.

## Audit and Change Workflow

For an audit or a change that affects history, trace at least one important
point through the full path:

```text
controller read -> decode and quality -> timestamp -> local persistence
-> rollup or outbox -> query/API -> trend display -> retention or delivery
```

At each boundary, check that point identity, units, timestamp meaning, status,
and provenance remain intact. Then inspect these failure and aging cases as
they apply:

- delayed, duplicate, out-of-order, and missing samples;
- communication loss, partial register reads, decode failures, and stale live
  values;
- process restart, database busy/locked errors, interrupted cleanup, and
  recovery after an extended outage;
- daylight-saving or system-clock correction, while persisted event order
  remains UTC and elapsed scheduling remains monotonic;
- exact raw and total-retention cutoffs, bucket boundaries, and repeated
  cleanup/rollup runs;
- database logging disabled, export disabled, and endpoint unavailable;
- counter reset, rollover, controller replacement, and invalid counter reads;
- old versus new catalog definitions and discrete state/fault transitions.

Prefer deterministic tests using a fake clock and representative fixtures to
waiting through real time. Test the invariant, not an implementation detail:
for example, repeated rollup produces the same bucket values, a failed export
is retained, a gap remains visibly a gap, and a purge never removes protected
or newer data. For scale risks, use representative database copies or
synthetic histories and measure query/cleanup duration, database growth, and
lock impact; do not run destructive experiments on a live historian.

When reviewing a trend, confirm that the selected time range is actually
available, sampling gaps are visible, point counts do not silently truncate
the requested history, and rollup resolution and extrema are identifiable.
The graph must not imply measured values between samples across long gaps or
outages.

### Evidence-based rating

If asked to rate the time-series implementation, rate these dimensions
separately: acquisition/provenance, timestamp and gap semantics, storage and
rollup correctness, trend fidelity, retention/recovery, capacity/runtime
behavior, and delivery lifecycle. For each, use **Pass**, **Needs work**,
**Fail**, or **Not assessed**, and cite the implementation or test evidence.
Do not turn missing evidence into a pass. Give an overall score only when the
user asks for one; label it as a project-specific heuristic, never as ISA,
historian-vendor, or regulatory certification. Silent misrepresentation of a
gap/value, premature irreversible data loss, or unrecoverable queue loss
should weigh more heavily than cosmetic or analytical omissions.

## Compression and Historian Behavior

Compression changes what future operators and diagnostics can recover. Before proposing it, measure actual storage growth and decide which data classes can tolerate loss. Preserve raw points, event/state transitions, quality changes, counter resets, and outage boundaries unless a specific policy explicitly accepts otherwise.

For the evaluation checklist, load [historian-compression.md](references/historian-compression.md). For the swinging-door slope constraints and reconstruction-error derivation, load [mathematical-reference.md](references/mathematical-reference.md#swinging-door-equations).

## SullairLink Context

Check the current implementation and docs before changing assumptions. The
current project documentation describes process/status polling every 30
seconds, controller counters every five minutes, raw numeric retention for 30
days, hourly numeric min/average/max/first/last rollups, and a configurable
history retention window (365 days by default). Local history recording can
be disabled while polling and configured remote delivery continue. Remote
outbox semantics are documented in `docs/DATA_DELIVERY.md`.

These are documented defaults, not invariants: read the active configuration
and code.
In particular, do not assume structured state/fault values are numerically
rolled up or that their retention matches numeric trends unless the current
implementation proves it.

For project changes, follow `AGENTS.md`: keep Python package code under
`src/sullairlink/`, preserve explicit types for empty collections, run Python
tests with `PYTHONPATH=src;.` from the repository root, and keep generated or
local database files out of commits.

## Source

This skill is an operational adaptation, not a reproduction, of the
educational chapter [Time Series Basics — Data Analytics for Chemical
Engineers](https://www.medford.chbe.gatech.edu/DA4CHE/6-advanced_topics/Topic6.1-Time_Series_Basics.html).
The chapter discusses temporal dependence, missing-value handling, smoothing,
and historian compression. Its examples are educational; validate any
algorithm, assumptions, or numeric bounds against the implementation and
the machine's requirements before applying them.
