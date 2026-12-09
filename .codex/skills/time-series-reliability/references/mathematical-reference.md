# Time-Series Mathematical Reference

Detailed equations for time-series operations in the SullairLink Time-Series Reliability skill. Load this reference when interpreting the linked chapter, reviewing smoothing/statistical analysis, calculating rates or rollups, or assessing compression fidelity.

Primary source: [Time Series Basics — Data Analytics for Chemical Engineers](https://www.medford.chbe.gatech.edu/DA4CHE/6-advanced_topics/Topic6.1-Time_Series_Basics.html).

## Mathematical Reference

The first section writes some concepts from the linked chapter as explicit
equations, including formulas the chapter states and formulas directly
implied by its examples. The section labeled **Additional operational
formulas** contains standard relationships added for this project; those are
not quotations from the chapter. These are reference definitions, not a
requirement to add statistical modeling to the HMI. Confirm that sample
interval, units, missing-data policy, and assumptions match the actual signal.

### Components and interpolation

An additive decomposition is

```text
x_t = T_t + S_t + C_t + epsilon_t
```

where `T_t` is trend, `S_t` is seasonality, `C_t` is longer or irregular
cyclic behavior, and `epsilon_t` is residual/noise. When seasonal amplitude
scales with level, a multiplicative form may be more suitable:

```text
x_t = T_t * S_t * epsilon_t
```

These decompositions are conceptual; do not imply that SullairLink has
estimated these components unless it actually runs and validates such a model.

For two valid observations `(t_a, x_a)` and `(t_b, x_b)`, linear
interpolation at a time `t` strictly between them is

```text
x_hat(t) = x_a + ((t - t_a) / (t_b - t_a)) * (x_b - x_a)
```

This assumes a straight-line path during the gap. The formula does not make
the estimate a measurement. Limit it to short, defensible gaps and retain the
missing interval and source endpoints. It is undefined when `t_b = t_a`;
duplicate timestamp handling must be explicit.

### Smoothing

A trailing moving average over `M` equally spaced samples that includes the
current sample can be written as

```text
MA_t = (1 / M) * sum_{j=0}^{M-1} x_{t-j}
```

The chapter's displayed equation instead averages the `M` prior samples and
excludes the current sample:

```text
MA_t = (1 / M) * sum_{j=1}^{M} x_{t-j}
```

These are adjacent but different window conventions; they are not equivalent
for the same label `t`. The chapter also demonstrates a rolling-window API,
whose default alignment may include the current row. Verify the actual
library's behavior before matching the equation. State whether the current
point is included and whether a full window is required. A row-count window is
a duration only when samples are equally spaced. A centered or retrospective
average can use future points relative to its label, so do not present it as
a live causal value.

Simple exponential smoothing is recursive:

```text
y_t = alpha * x_t + (1 - alpha) * y_{t-1},    0 < alpha <= 1
```

Here `x_t` is the current sample and `y_t` is the smoothed output. Larger
`alpha` responds faster and smooths less; smaller `alpha` smooths more and
responds more slowly. Define initialization (`y_0`), treatment of gaps, and
whether updates use actual elapsed time. The ordinary recurrence assumes a
regular sample cadence. For irregular streaming samples, a time-aware decay
may use `alpha_t = 1 - exp(-Delta_t / tau)`, then the same recurrence with
`alpha_t`; `Delta_t` is elapsed time and `tau` is a documented time constant.
Validate that choice against the intended physical response before use.

### Additional operational formulas: rates, averages, and rollups

The following formulas are added as operational reference; the linked chapter
does not present these as its equations.

For two observations, a simple observed rate is

```text
rate = (x_b - x_a) / (t_b - t_a)
```

Use consistent time units and handle `t_b <= t_a`, gaps, counter resets, and
rollovers explicitly. For a cumulative counter, a negative difference may
mean reset or rollover rather than negative consumption.

A sample mean is

```text
x_bar = (1 / n) * sum_{i=1}^{n} x_i
```

It gives every row equal weight, not every second equal weight. For an
irregular signal interpreted as piecewise linear over `[t_0, t_n]`, the
time-weighted mean under that interpolation assumption is

```text
x_time_mean = (1 / (t_n - t_0)) * integral[t_0 to t_n] x_hat(t) dt
```

For linear segments between consecutive readings, the corresponding
trapezoidal estimate is

```text
x_time_mean ~= (1 / (t_n - t_0)) *
               sum_{i=1}^{n} ((x_{i-1} + x_i) / 2) * (t_i - t_{i-1})
```

This too assumes the line between points is representative. State the
assumption and do not bridge invalid or excessively long intervals. A
min/average/max rollup must specify whether `average` is the sample mean or a
time-weighted estimate.

### Autocorrelation and partial autocorrelation

For lag `k`, the chapter's sample autocorrelation estimate is

```text
rho_hat_k =
  sum_{t=1}^{n-k} ((x_t - x_bar) * (x_{t+k} - x_bar))
  ----------------------------------------------------------------
  sum_{t=1}^{n} (x_t - x_bar)^2
```

It is signed, so negative relationships remain visible. The chapter contrasts
this with Pearson correlation recomputed separately on each pair of shifted
windows, and with `r^2`; those are not interchangeable. The global-mean ACF
assumes a sufficiently stable mean. Missing points, irregular time spacing,
trends, and seasonality need explicit treatment before interpreting a lag as
fixed elapsed time.

PACF at lag `k` is the direct linear association after accounting for
intermediate lags. One conceptual regression form is

```text
x_t = sum_{i=1}^{M} (w_i * x_{t-i}) + epsilon_t
```

The coefficient at lag `k` in the appropriately specified regression
describes the direct contribution of that lag conditional on the intervening
lags. PACF/ACF plots are diagnostic tools; statistical significance does not
establish causation or a safe operating limit.

### Stationarity, testing, and differencing

Weak stationarity informally requires a constant mean, constant finite
variance, and autocovariance that depends on lag rather than absolute time:

```text
E[x_t] = mu
Var(x_t) = sigma^2
Cov(x_t, x_{t-k}) = gamma_k
```

The Augmented Dickey-Fuller (ADF) test has a unit-root / non-stationarity null
hypothesis. A small p-value is evidence against that null under the test's
assumptions. A p-value is **not** the probability the series is stationary;
the chapter's illustrative `1 - p_value` label must not be interpreted as a
posterior probability. Consider deterministic trend/constant terms, sample
length, structural breaks, and residual autocorrelation when interpreting an
ADF result.

First differences are

```text
Delta x_t = x_t - x_{t-1}
```

They remove a linear level trend in many cases, but may amplify noise and do
not necessarily remove seasonality or other non-stationarity. For irregular
samples, a time-normalized change is `(x_t - x_{t-1}) / (t_t - t_{t-1})`,
which is a rate and has different units from a difference. Neither transform
should replace the original values in an operator history.

## Compression concepts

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

For the full swinging-door formulas and error bound, see the `Swinging-door equations` section below.


### Swinging-door equations

For the raw-point variant in the chapter, let the last archived pivot be
`(t_0, y_0)`, let `delta > 0` be the tolerance, and let each later reading be
`(t_i, y_i)` with `t_i > t_0`. A candidate straight-line slope `s` through
the pivot keeps reading `i` within tolerance exactly when

```text
| y_0 + s * (t_i - t_0) - y_i | <= delta
```

Equivalently, that point permits slopes in the interval

```text
(y_i - delta - y_0) / (t_i - t_0)
    <= s <=
(y_i + delta - y_0) / (t_i - t_0)
```

For all readings since the pivot, maintain the intersection of these
intervals using the tightest bounds:

```text
s_max = max_i ((y_i - delta - y_0) / (t_i - t_0))
s_min = min_i ((y_i + delta - y_0) / (t_i - t_0))
```

The feasible corridor closes when `s_max > s_min`. The described algorithm
then archives the previous raw point and restarts the corridor from that
point. With this raw-point representative, the chapter derives the bound for
an interior reading `j` of the segment ending at archived point `k`:

```text
| reconstruction_j - y_j |
  <= delta + delta * ((t_j - t_0) / (t_k - t_0))
  < 2 * delta
```

Thus `delta` is not the strict reconstruction-error guarantee for this
variant; error can approach `2 * delta`. The chapter notes that storing a
point on the feasible slope boundary/wedge can recover a `delta` bound, but
that representative is a synthetic value that was never measured and may
compress less. Treat that as a distinct algorithm and provenance contract.

The doors use elapsed timestamps, not sample indices. Guard against
non-increasing timestamps (`t_i - t_0 <= 0`), missing intervals, invalid
quality, and discrete transitions. Keep endpoints, and force a segment break
at outages, state/fault changes, resets, and quality changes. For each point,
validate the reconstructed series using

```text
max_error = max_i |x_i - x_hat_i|
compression_ratio = number_of_input_points / number_of_stored_points
```

Report the actual measured error and the theoretical bound separately. Test
the exact implementation; do not infer a guarantee from a method's name.
