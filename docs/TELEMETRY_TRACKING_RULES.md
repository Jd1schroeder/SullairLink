# Telemetry tracking rules

**Status:** Pilot baseline implemented in the collector. These rules describe what SullairLink tracks for AI analysis. Register keys and address details are maintained in [the compressor data map](COMPRESSOR_DATA_MAP.md); the Registry Explorer marks the same runtime selection and cadence. Do not copy address definitions into this policy.

## Purpose

The AI endpoint is already configured and its analysis behavior is outside this project's scope. SullairLink's job is to deliver useful, correctly identified compressor telemetry, including enough context to interpret data gaps and accumulated use.

## Pilot scope: one compressor

The first deployment monitors exactly one selected compressor asset:

- Nameplate model: `SN5509V 75 AC`
- Nameplate serial number: `202202090013`
- Nameplate rating: 75 hp, 125 psi, 341 CFM
- Current project Modbus endpoint: `169.254.1.3:502`, device ID `1` (confirm this address is the pictured asset's endpoint when configuring deployment)

Sullair's [SN Series brochure](https://america.sullair.com/sites/default/files/2019-04/LIT%20Sullair%20SN%20Series%2055-75%20Brochure_SAPSNSeries201903-1_EN.pdf) says 75-100 hp units include the 7-inch Sullair Touch Screen (STS) controller, so use the STS register profile for this asset. Sullair's [model data sheet](https://www.sullairinfo.com/Downloads/CAGI-000679_02_SN5509V%20AC.pdf) identifies SN5509V AC as a VSD compressor. WS Controller points are outside this pilot. Do not discover or poll neighboring compressors, build fleet views, or compare machines in this phase. The current application configures one Modbus host/device target at a time.

## Rules for including a point

Track a point only when it answers a stated analysis question or supplies necessary context. Before enabling it for a controller model:

1. Confirm the register and function code against the applicable manual or validated controller evidence.
2. Record controller/model scope, documented address, width, word order, unit, scale, and decode meaning in the data map.
3. Preserve the raw register words alongside the decoded value.
4. Represent invalid, missing, stale, or failed readings with an explicit quality/status field; never turn them into zero.
5. Include capture time in UTC, compressor identity, controller identity/profile, and poll group/cadence.
6. Keep application access read-only. Do not collect holding-register settings as routine telemetry unless a specific analysis need justifies a read and the protocol is validated.
7. Add a new point only with its purpose, evidence level, model scope, and sampling interval documented in the map and this policy.

## Implemented pilot tracking set

The 19 default pilot register keys, addresses, units, and scales are listed in
the data map's **Current scheduled collection** table. Pilot presentation
metadata is declared as `PILOT_TELEMETRY` in
`src/sullairlink/collection/collector.py`. Operators can enable additional
catalog registers with validated Modbus read functions (3 or 4) and set
per-register polling and recording policies from Registry Explorer; those
policies are persisted in SQLite. New catalog entries are disabled by default
and should be confirmed for the installed controller before enabling. Catalog
log entries without a validated function code remain unavailable for polling.

### Operating and fault context - sample every 30 seconds

For the in-scope STS compressor, sample the active fault, operating mode, and operating state. Include communication state, poll result, read errors, and stale-data indication as collection metadata.

The initial feed uses periodic samples; event-triggered export is deferred to keep the first integration simple.

Treat `fault` as a numeric code. Include a human-readable fault description only when the code-to-description mapping has been verified against the applicable manual; retain the raw code for unknown values.

### Process condition, demand, and load - sample every 30 seconds

For an STS profile, sample package and network pressures, delivery and airflow, discharge temperature, and package power and current, as listed in the data map.

These values give the agent context to distinguish changing demand from changing compressor behavior. Reassess the interval after observing controller response, endpoint volume, and analysis quality.

### Variable-speed drive points - exclude scan-derived mappings in this pilot

Although this compressor is a VSD model, the project's scan/HMI-derived VFD status mappings are provisional rather than documented STS points. Field validation is out of scope for this pilot, so exclude those mappings and the separate WS Controller measurement set. The documented package-level power, current, delivery, and airflow points remain in the initial set.

### Accumulated use - sample every 5 minutes

Sample the machine-powered, compressor-enabled, motor-running, compressor-loaded, and full-load durations, plus motor starts and load cycles, as listed in the data map.

These counters have minute/count resolution in the current catalog. A five-minute cadence avoids repeatedly exporting unchanged values while retaining usage context. Preserve counter reset/decrease events rather than silently treating them as normal consumption.

### Warnings - deferred until bit meanings are mapped

Do not send anonymous warning bitfields as though the AI can interpret them. First map each bit to its documented warning label for the applicable STS controller. Then track bit transitions with operating/fault changes and include the decoded labels and original raw words. This is documentation work; field/HMI validation is outside the pilot scope.

### Machine identity - at startup and when changed

Where applicable and validated, capture controller software identity, board serial numbers, hardware part numbers, and relevant compressor/model identity. These identify which register profile and analysis baseline apply; they are not routine high-frequency telemetry.

## Defer from routine AI telemetry

Do not routinely track these until a concrete analysis need and validated read plan exist:

- Controller internal diagnostics such as ticks and loop counters.
- Detailed sequencing arrays and configuration/scheduling settings.
- Large VFD recent/lifetime histograms.
- User-data and adjustment logs whose function code is not validated.
- Undocumented, ambiguous, or provisional registers.

Some deferred points may be useful for targeted troubleshooting or future analysis. Their presence in the register map does not make them part of the routine collection set.

## Delivery and data quality

- The target export cadence should match the tracking cadence, with local durable queuing for outages.
- Do not make remote delivery depend on optional dashboard display preferences.
- Send both raw and decoded values with unit, timestamp, status, and register key. Include poll start/finish, connection state, and error context.
- Preserve event ordering and capture timestamps across retries; deduplicate using stable event identifiers.
- Make missed polls and offline intervals visible to the AI endpoint. A stream of successful values alone must not imply continuous observation.
- Bound batches by time and size, and confirm endpoint limits before deployment.

### Adjustable ingestion pause

The Pi can pause routine local history and remote telemetry when configured
register conditions match. The **Settings → Ingestion pause** page stores the
selected readable analog or machine-status registers, comparison operators,
condition combination, consecutive pause/resume sample counts, and whether a
controller communication failure should pause ingestion. The initial defaults
use invalid network pressure or pressure above 175 PSIG as a pause condition;
175 PSIG is an operator-provided working assumption, not a vendor limit.

While paused, the collector continues polling only the selected monitor
registers. It sends one `poll.availability_transition` marker on pause and one
on resume, and suppresses ordinary measurements between those transitions.
An unreachable controller is reported as a communication condition; it does
not by itself prove electrical power loss. Validate conditions against known
compressor on/off cycles before relying on the resulting interpretation.

## Current behavior versus proposal

The defaults use a 30-second baseline for process/status points and a
300-second per-register override for counters. Per-register policies can save
on a timer, when the value changes, or when a threshold trigger enters/leaves
its condition. Configured ingestion pause rules can suppress ordinary
measurements and emit only pause/resume transitions until the monitored
registers indicate recovery. See the collection policy section in
`docs/STORAGE.md`.

The collector now queues periodic 30-second process/status samples, five-minute usage counters, compressor model/serial metadata, and offline poll events when remote export is enabled. No AI behavior or field/HMI validation is included.

## Remaining deployment inputs

1. Confirm the configured Modbus endpoint belongs to serial `202202090013`.
2. Set the already-configured AI endpoint URL and credentials in SullairLink's delivery settings.
