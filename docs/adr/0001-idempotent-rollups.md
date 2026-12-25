# ADR 0001: Recompute rollups from raw events instead of incrementing them

Status: accepted

## Context

Batches are retried by SDKs and redelivered when a worker dies. Increments need exact bookkeeping, and distinct counts (owners, endpoints, resources) cannot be incremented at all.

## Decision

A batch is stored in one transaction with a ledger row keyed by service and batch id, and marks the minutes it touches as dirty. A separate task locks and removes dirty marks and recomputes those minutes from raw events, replacing the rollup rows. Tasks are acknowledged after commit.

## Consequences

Running either step twice is harmless. Late events use the same path as normal ones. Distinct counts and minute percentiles are exact. The cost is reading a minute again when new events arrive, bounded by the 10 second tick, and raw events must be kept longer than the maximum event age (24 hours).

## Alternatives considered

Atomic increments in the ingest transaction: cheaper, but no distinct counts and contention on hot rows. Deduplication in Redis: a batch could be marked as seen and then lost.
