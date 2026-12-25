# ADR 0003: Partition raw events by day and keep rollups

Status: accepted

## Context

Hosted storage is limited to 1 GB. Deleting many rows leaves bloat and costs compute time.

## Decision

request_event is range partitioned by UTC day, without primary key or foreign keys and with one index. Retention drops partitions. Rollups are ordinary tables with 14 and 7 days of history, deleted in small chunks. A daily size check shortens raw retention, and ingestion stops before the storage is full.

## Consequences

Expiry is immediate and free of bloat. Raw retention can never be below two days, because late events need the raw rows of their minute. There is no uniqueness check on events; the batch ledger provides it.

## Alternatives considered

TimescaleDB: not available on every free host. Deleting rows: bloat. A default partition: hides a missing partition and makes adding one later expensive.
