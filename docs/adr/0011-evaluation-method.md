# ADR 0011: Tune and report on separate seeds

Status: accepted

## Context

Published precision and recall are worthless if thresholds were tuned on the same runs. A weekly baseline cannot be tested in real time.

## Decision

The simulator is seeded and draws the difficulty of each scenario from ranges. Tuning, reporting and the CI gate use disjoint seed blocks. The report records a hash of the thresholds and a list of all report runs. If a report leads to a change, the next report uses new seeds. A frozen clock and an in-memory rollup store let the production detectors run through virtual days.

## Consequences

The figures are reproducible and do not come from the tuning data. They still describe synthetic traffic written by the same team, and the report says so. The in-memory store must match the SQL one, which an integration test checks.

## Alternatives considered

Replaying through the full stack: realistic but too slow for many seeds; a few scenarios are covered by integration tests instead. Public intrusion data sets: based on network packets, without route or owner information.
