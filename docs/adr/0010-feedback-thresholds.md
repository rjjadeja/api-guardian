# ADR 0010: Derive thresholds from counted feedback with hard bounds

Status: accepted

## Context

False positive feedback must make a detector quieter for a service, but must not blind it or depend on click order.

## Decision

The effective threshold is the default, or a manual value, times 1.25 to the power of the number of false positives in the last 90 days, limited to half and three times the default (narrower for the outlier model). It is recalculated from the count in the same transaction as the triage change.

## Consequences

Repeated clicks count once, feedback can be withdrawn, and old feedback fades. Conditions on the size of a change scale with the threshold, so feedback also matters for extreme scores. A detector cannot be disabled by accident.

## Alternatives considered

Multiplying the stored value on each click: not idempotent and not reversible. Learning a classifier from feedback: far too few labels per service. Suppressing the exact subject only: does not generalise.
