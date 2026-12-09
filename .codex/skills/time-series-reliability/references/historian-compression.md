# Historian Compression Guidance

Load this reference when evaluating or changing historian compression. For exact equations and the raw-point variant error bound, also read [mathematical-reference.md](mathematical-reference.md#swinging-door-equations).

Background source: [Time Series Basics — Data Analytics for Chemical Engineers](https://www.medford.chbe.gatech.edu/DA4CHE/6-advanced_topics/Topic6.1-Time_Series_Basics.html).

## Compression and Historian Behavior

Compression is a storage policy, not a display-only optimization. Before
adding it, establish which data classes may be compressed and what fidelity
operators and diagnostics require. Prefer lossless database/storage
compression when it meets the capacity goal.

Swinging-door trending is a lossy, tolerance-based method that keeps points
needed to approximate a piecewise-linear signal. Its tolerance is in the
measurement's engineering units, and the reconstruction error depends on the
specific variant and which representative points it stores. Do not assume an
implementation guarantees the configured tolerance without proving and
testing that bound. The educational source linked below describes a raw-point
variant whose stated worst-case reconstruction bound can approach twice its
door tolerance.

Use the mathematical reference for the corridor equations and reconstruction bound. Do not infer a fidelity guarantee from the algorithm name; prove and test the exact implementation.

If compression is proposed:

- First measure current storage growth and identify whether payloads, indexes,
  raw observations, or rollups dominate.
- Define per-point tolerances in engineering units based on instrument
  accuracy and operational use; a single numeric tolerance is not meaningful
  across pressure, temperature, current, and counters.
- Preserve endpoints, state changes, alarm/event context, counter resets,
  quality transitions, and offline boundaries. Never compress discrete states
  as though they were continuous numeric signals.
- Test flat signals, ramps, noise, spikes, step changes, irregular timestamps,
  duplicate times, and gaps. Measure compression ratio and worst-case
  reconstruction error on representative machine data.
- Keep algorithm/version/tolerance provenance and a way to distinguish raw
  from compressed or reconstructed values. State whether remote export is raw;
  local compression must not silently alter the export contract.
- Do not change the ingestion, retention, or fidelity policy based solely on
  a demo dataset's compression ratio.
