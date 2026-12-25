# ADR 0002: Store a fixed logarithmic histogram for latency

Status: accepted

## Context

Charts, baselines and detectors need percentiles over windows and over endpoints. Percentiles of parts cannot be averaged into a percentile of the whole.

## Decision

Each minute row stores 64 counters with bucket bounds 2^(i/4) milliseconds. Histograms are added element by element, and quantiles are read by geometric interpolation. Exact minute percentiles are stored as well, for display only.

## Consequences

Merging is exact and works in plain SQL. The relative error is bounded by the bucket width of 19 percent and is usually much smaller. Values above about 46 seconds share one bucket. Each row grows by about 280 bytes.

## Alternatives considered

t-digest: better tails, but needs an extension or merging in Python and gives order dependent results. Reading raw events: only possible for three days. DDSketch with a dynamic range: same idea with more code for no practical gain here.
