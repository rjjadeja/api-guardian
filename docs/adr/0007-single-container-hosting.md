# ADR 0007: Run API, worker and scheduler in one container when hosted

Status: accepted

## Context

The free plan offers one web service with 512 MB and no background workers, and it sleeps without traffic.

## Decision

The hosted image starts uvicorn and one Celery worker with solo pool and embedded beat under a supervisor. Docker Compose runs the same image as separate containers. The API process does not load scikit-learn. Periodic jobs are driven by overdue checks, not by the time of day.

## Consequences

The code is the same in both setups. A long task delays others in the hosted setup, so tasks are short and the simulator works in slices. A memory problem in one process can restart the whole container; tasks are idempotent, so this is safe.

## Alternatives considered

An in-process scheduler without Celery: less memory, but a different architecture locally and hosted. A paid worker: outside the budget.
