# SullairLink local storage

SQLite storage and additive schema migrations are implemented in
[`src/sullairlink/storage/database.py`](../src/sullairlink/storage/database.py)
and [`schema.py`](../src/sullairlink/storage/schema.py).

The initialized database is:

```text
data/sullairlink.sqlite3
```

It contains:

- a versioned copy of the register catalog;
- compressor identity and connection settings;
- poll-run records with connection state and error counts;
- raw register words and decoded values;
- numeric rollups, discrete state transitions, counter anomaly events, and
  per-register collection policies.

The storage layer does not contact the compressor and does not expose Modbus
write operations.

All timestamps written by the storage layer use canonical UTC ISO-8601 text
with six fractional digits and a trailing `Z` (for example,
`2026-12-01T00:00:00.123456Z`). Timestamp inputs must include `Z` or an
explicit numeric UTC offset; offset-aware values are converted to UTC before
they are persisted or used in range and retention comparisons. Naive datetime
objects and strings without an offset are rejected, and fractions finer than
microseconds are rejected rather than silently truncated. API range responses
also return canonical UTC timestamps. Existing rows are not rewritten on
upgrade; chronological range, ordering, and retention operations interpret
their stored offsets as instants.

When SullairLink runs, its read-only background collector initializes this
database, synchronizes the catalog, and samples the selected STS process and
status points every 30 seconds by default. The seven controller counters are
sampled every five minutes. Process and status numeric observations are
retained raw for 30 days by default, then compacted into hourly
min/average/max/first/last rollups. Cumulative counter observations are not
averaged into new rollups; their raw samples remain available for the total
history retention window (365 days by default).
The hourly cleanup pass rolls up at most 100 closed hourly register buckets
and purges at most 5,000 rows from each history table. A backlog is resumed on
the next hourly pass. Rollup rows and their raw-source completion markers commit
in one SQLite transaction; the trend API then counts the rollup instead of those
raw rows. Raw numeric observations are eligible for deletion only after their
rollup is committed, or after the total history retention cutoff has passed.
The newest incomplete hour remains raw until its bucket closes. Counter
readings are validated against their unsigned register words. A decrease is
recorded as a reset candidate unless the prior value is at least 90% of the
32-bit maximum and the new value at most 10%, which is recorded as a likely
rollover. The corresponding modular delta is `(2^32 - previous) + current`;
the raw negative delta is never interpreted as usage. A decrease across at
least 75% of five or more valid counters in one poll is recorded as a possible
controller reset or replacement, since these registers cannot identify the
hardware or distinguish those causes. Invalid read streaks create one event
when the streak starts and another when reads recover. Counter event history is
retained for the total history retention window. Counter trend buckets use the
last valid reading in each bucket, not an average; their gap threshold uses the
counter polling interval. Event markers break the line at resets, rollovers,
and invalid reads. Older counter rollups created by
previous software versions are presented using their last value and labeled as
interval data; aged-out legacy reset events cannot be reconstructed. Each purge
transaction is bounded per table, so a large backlog is drained over repeated
passes while undelivered outbox-linked observations remain protected. Rollups
remain available through the trend API until the configured retention window
expires. If the compressor is offline, the next due poll is recorded with
`connection_state = 'offline'` so connection history remains visible.

Trend requests accept a UTC start and end time. The dashboard offers 24-hour,
7-day, 30-day, 90-day, 365-day, and all-retained-history ranges. Each response
is bounded to at most 2,000 time buckets spanning the requested interval;
readings within each bucket are combined using a sample-count-weighted average
and the UI reports the effective bucket width and represented reading count.
This keeps older history reachable without returning only the latest rows.
Each history point retains its requested bucket bounds, contributing source
bounds, source resolution, rollup provenance, and numeric minimum and maximum.
The trend shows the minimum-to-maximum envelope as muted shading and places
an interval average at the midpoint of its represented time span. This retains
extrema but cannot show their order or timing within the interval; use raw
history for detailed analysis. Trend lines break at recorded offline polls for the
selected register's poll group and at gaps longer than `max(2.5 × configured
history interval, 2 × bucket width)`. Shorter timing jitter stays connected.
Breaks are null chart points; values are never interpolated across missing
data. Offline poll cause is available only while its poll record remains in
the configured local history retention window; gaps still break based on
timestamps after detailed poll records age out.

When local database logging is enabled, structured register decoders (state,
mode, fault, bitfield, identity, and unit codes) are recorded separately in
`discrete_state_events`. The first
observed value and each later decoded-value,
decoder, or quality change records event time, prior and new value, raw words,
status/error, register definition, decoder, and catalog version. Repeated
unchanged polls do not create duplicate events. These values are never
averaged or included in numeric rollups. Transition events follow the
configured total history retention period (365 days by default), independently
of the shorter raw numeric retention period. The trend view lists the event
history over the selected time range, up to 5,000 latest events, and reports
when a narrower range is needed to see older events. Transitions that start
and end between recorded polls cannot be reconstructed. On upgrade, retained
raw discrete observations are backfilled into the transition log once before
normal collection continues.

The live dashboard includes a `Database logging` toggle. Turning it off keeps
Modbus polling and configured remote export active but skips local poll-run
and register-observation inserts. Scheduled rollup and retention cleanup
continues while recording is disabled; old data remains only through its
configured retention window. The setting is runtime-only and defaults to ON
after a restart.

## Per-register collection policy

The baseline poll interval is configured under **Settings → Data collection**.
Each supported register can use that baseline or an individual poll interval
from its Registry Explorer details. Existing process/status pilot points use
the baseline; the seven existing counters keep a 300-second per-register
override. Additional collection choices are limited to catalog entries with a
defined Modbus read function: input-register reads (function 4) and
holding-register reads (function 3). The application issues read requests only;
it never writes to controller registers. Additional registers are disabled by
default; confirm controller/model applicability before enabling one. Catalog
log entries without a validated read function cannot be scheduled. Enabling
many registers at short intervals increases controller request volume and local
history growth.

Polling and recording are separate. A register can save on a timer, on value
change, or when a trigger condition changes state. A blank save interval uses
that register's poll interval. Numeric change thresholds use decoded engineering
units; discrete decoded values use exact changes. Trigger rules support above,
below, and equals comparisons. Triggers are evaluated on each read and save
both entry into and exit from the matching condition. The first reading and
quality changes are always retained. Since trigger evaluation depends on a
read, a trigger cannot be detected faster than that register's poll interval.

Global and per-register policies are stored in SQLite and survive a restart.
Only readings selected by their save policy are added to local history and
remote export; live snapshots still update on every successful read. Offline
polls remain recorded as connection events.

## Collector usage

```python
from storage.database import RegisterObservation, SullairDatabase

db = SullairDatabase()
db.initialize()
catalog_version = db.sync_catalog()
compressor_id = db.ensure_compressor()

db.record_poll(
    compressor_id=compressor_id,
    catalog_version=catalog_version,
    poll_group="fast",
    source="scheduled",
    connection_state="connected",
    observations=[
        RegisterObservation(
            register_key="package_discharge_pressure",
            raw_words=(1607,),
            decoded_numeric=100.4375,
            unit="PSIG",
        )
    ],
)
```

Values are stored as raw words plus typed decoded fields. Counters should be
stored as numeric minutes or counts; the dashboard can format them as
hours:minutes later.
