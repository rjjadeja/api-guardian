# ADR 0008: Use Redis as a bounded queue and for live messages

Status: accepted

## Context

The hosted Redis compatible instance has 25 MB, 50 connections and no persistence.

## Decision

The ingest queue holds at most 200 compressed batches; beyond that, or when Redis fails, ingestion answers 503 within about 2 seconds and the SDK retries. Eviction is disabled. There is no result backend. Live messages use one capped Redis stream per service, read by one connection per API process.

## Consequences

Load is pushed back to SDK queues instead of exhausting memory. If Redis restarts, batches that were queued at that moment are lost although they were accepted. For monitoring metadata this is acceptable and documented.

## Alternatives considered

Writing batches to PostgreSQL before answering: no loss, but every request then waits for the database and wakes it. PostgreSQL LISTEN and NOTIFY: not available through the transaction mode pooler. Redis publish and subscribe: cannot replay after a reconnect.
