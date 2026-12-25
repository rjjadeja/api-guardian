# High level design

API Guardian receives metadata about HTTP requests from customer applications, keeps live health per endpoint, detects unusual traffic and misuse, groups detections into incidents and explains them. It never receives request or response bodies, header values, query strings or tokens, and it never blocks traffic.

Details are in [lld.md](lld.md), the database in [schema.md](schema.md), the HTTP interface in [../api/openapi.yaml](../api/openapi.yaml), and the reasons for the main choices in [../adr](../adr).

## Context

```mermaid
flowchart LR
    DEV[Developer] -->|adds the SDK| APP[Customer application]
    CLIENTS[API clients] -->|requests| APP
    APP -->|metadata batches| AG[API Guardian]
    ONCALL[On call engineer] -->|dashboard| AG
    AG -->|incident evidence only| LLM[Language model provider]
```

## Components

```mermaid
flowchart LR
    HOST[Customer application with SDK middleware] -->|batched metadata| ING[Ingestion API]
    SIMU[Traffic simulator] --> ING
    ING --> RQ[(Redis queue)]
    RQ --> W1[Worker: persist batch]
    W1 --> DB[(PostgreSQL: daily event partitions, minute rollups)]
    BEAT[Scheduler] --> W2[Worker: rollups]
    BEAT --> W3[Worker: detectors]
    BEAT --> W4[Worker: maintenance and training]
    W2 --> DB
    W4 --> DB
    W3 --> DB
    W3 --> ML[Isolation Forest and robust baselines]
    W3 --> INC[Incident correlator]
    INC --> DB
    W3 --> RS[(Redis streams)]
    RS --> API[Application API]
    UI[React dashboard] -->|JSON| API
    API -->|Server Sent Events| UI
    API --> DB
    API --> REP[Report writer]
    REP --> LLM[Language model]
    REP --> TMPL[Template fallback]
```

| Component | Responsibility | If it fails |
|---|---|---|
| SDK (Python, Node) | capture metadata, batch, retry | the host application is unaffected; events are dropped after a bounded time |
| Ingestion API | authenticate the key, validate, queue, answer 202 | the SDK retries with the same batch id |
| Redis | task queue, live messages, counters | ingestion answers 503 quickly; the dashboard falls back to polling |
| Persist worker | store events once per batch id | the task is delivered again |
| Rollup worker | recompute changed minutes | minutes stay marked and are recomputed on the next tick |
| Detection worker | evaluate each finished minute, update incidents | continues from the watermark, at most 15 minutes back |
| Maintenance | partitions, retention, baselines, models, recommendations | overdue jobs run on the next tick |
| Report writer | explain an incident | the template report is used |
| PostgreSQL | all durable state | `/health` answers 503; batches wait in Redis |

## From request to alert

```mermaid
sequenceDiagram
    participant H as Host app with SDK
    participant I as Ingestion API
    participant R as Redis
    participant W as Worker
    participant DB as PostgreSQL
    participant A as Application API
    participant U as Dashboard
    H->>I: POST /ingest with batch id and key
    I->>I: authenticate, validate, check size
    I->>R: enqueue
    I-->>H: 202 Accepted
    R->>W: deliver batch
    W->>DB: store events once, mark minutes dirty
    Note over W: every 10 s
    W->>DB: recompute dirty minutes
    Note over W: 20 s after a minute ends
    W->>DB: load windows and baselines, run detectors
    W->>DB: save detections, update incident
    W->>R: publish to the service stream
    R->>A: new entries
    A-->>U: Server Sent Event
    U->>A: open incident, request report
```

Design delays: up to 5 s in the SDK, up to 10 s to the rollup, then 20 to 35 s after the end of the minute until evaluation. A problem that is clear from its first minute can therefore be reported about 1 to 2 minutes after it starts. These are figures derived from the intervals; measured times to detection belong in `docs/evaluation.md`.

## Data flow and storage

```mermaid
flowchart TD
    E[request_event, 3 days, partitioned by day] -->|recompute per minute| M[metric_minute, 14 days]
    E --> C[client_minute and client_route_minute, 7 days]
    E -->|daily samples| RD[endpoint_client_rate_day, 14 days]
    M -->|5 minute buckets| B[baseline]
    C --> B
    C -->|feature rows| F[Isolation Forest]
    M --> D[detectors]
    C --> D
    B --> D
    F --> D
    D --> DET[detection and evidence]
    DET --> INC[incident and timeline]
    INC --> REP[report]
    RD --> RL[rate limit recommendation]
```

Raw events exist to recompute minutes and are short lived. Everything the dashboard shows comes from rollups. Each metric row carries a latency histogram, because percentiles of parts cannot be combined into a percentile of the whole.

## Deployment

### Local

`docker compose up` runs every component separately.

```mermaid
flowchart LR
    subgraph compose[Docker Compose]
        WEB[web, host port 5183]
        API[api, host port 8083]
        WK[worker, two processes]
        BT[beat]
        SIM[simulator]
        PG[(postgres, host port 5443)]
        RD[(redis, host port 6383)]
    end
    WEB --> API
    SIM --> API
    API --> PG
    API --> RD
    WK --> PG
    WK --> RD
    BT --> RD
```

### Hosted

```mermaid
flowchart LR
    B[Browser] --> ST[Render static site]
    B -->|HTTPS and Server Sent Events| CT
    subgraph CT[Render free web service, one container, 512 MB]
        SUP[process supervisor] --> UV[uvicorn, one worker]
        SUP --> CW[Celery worker, solo pool, embedded beat]
    end
    UV --> KV[(Render Key Value, 25 MB)]
    CW --> KV
    UV --> NE[(Neon PostgreSQL, 1 GB)]
    CW --> NE
    UV --> LL[Language model provider]
```

Limits of the free plans, checked in December 2026, and what follows from them:

| Limit | Consequence in the design |
|---|---|
| 512 MB memory, 0.1 CPU | One uvicorn worker, one Celery process with the solo pool and beat embedded (`-B`). The API does not import scikit-learn. `OMP_NUM_THREADS=1`, `MALLOC_ARENA_MAX=2`. At most 10,000 training rows. Aggregation runs in PostgreSQL. |
| Sleeps after 15 minutes without inbound traffic | No job depends on a time of day; overdue jobs run after waking. Minutes without the platform are recorded as gaps, so they count neither as zero traffic nor as an outage. |
| Key Value: 25 MB, 50 connections, no persistence | Queue capped at 200 compressed batches, streams capped at about 200 entries, no result backend, policy `noeviction`. Expected use is about 20 connections. |
| Neon: 1 GB storage per project | Short raw retention, daily size check, ingestion stops before the database is full. |
| Neon: 100 compute unit hours and 5 GB transfer a month | Enough for about 400 active hours at the smallest size. Window aggregates are computed in the database, so little data crosses the network. |

Memory budget, a target to verify on the running container before release, not a measurement:

| Process | Budget |
|---|---|
| Supervisor | 25 MB |
| uvicorn | 130 MB |
| Celery worker including scikit-learn and a loaded model | 230 MB |
| Embedded beat (forked, shares pages) | 40 MB |
| Reserve | 87 MB |

If the sum does not hold, the first step is to train in a short lived child process, the second to disable the outlier model on the hosted demo with a visible note.

## Security and privacy

- Tenants are separated in every query; objects of other tenants look nonexistent.
- Ingestion keys and refresh tokens are stored as hashes; passwords with Argon2id.
- The SDK hashes client and owner identifiers before they leave the host. Route templates replace raw paths. The server drops unknown fields.
- Access tokens never appear in URLs, including the live stream.
- The language model receives numbered evidence with aliases instead of client identifiers and addresses, and no tenant name.
- Model files are signed before storage and verified before loading.
- Limits exist for request size, batches per key, login attempts, streams per user and model calls.

## Observability

Structured JSON logs with request id, task id, service id and duration, never tokens, keys or addresses. `GET /health` reports database, Redis, queue length, age of the last worker tick and the version. It answers 200 as long as the database works, with `degraded` when Redis or the worker is behind, and 503 when the database is unreachable.
