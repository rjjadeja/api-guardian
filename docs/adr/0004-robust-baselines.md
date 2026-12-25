# ADR 0004: Median and MAD per hour of week with an explicit fallback

Status: accepted

## Context

Traffic follows daily and weekly rhythm. Mean and standard deviation are distorted by the very outliers that should be found. A steady series has a MAD of zero, and new services have no weekly history.

## Decision

Baselines are median and median absolute deviation over 5 minute buckets per hour of week, then hour of day, then all history. Less specific scopes multiply the threshold by 1.25 and 1.5. The scale has a floor from sampling noise (Poisson or binomial) and a minimum relevant change. Minutes in incidents and minutes in which the platform was not running are excluded.

## Consequences

No division by zero, no alert for a trivial change on a steady series, and useful detection after a few hours. With 14 days of history an hour of week has at most 24 buckets, so the tails of a baseline are uncertain; size conditions in each rule compensate.

## Alternatives considered

Seasonal decomposition or forecasting models: more memory and tuning per series. A fixed threshold: ignores rhythm. A constant instead of a zero MAD: wrong for either small or large counts.
