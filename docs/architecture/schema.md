# Database schema

PostgreSQL 16 or newer. This document is the contract for Alembic migrations and for every query in the backend. The DDL below is normative; the diagram is a summary.

## Conventions

- All timestamps are `timestamptz` and are stored and compared in UTC. A "minute" is a timestamp truncated to the minute and means the half open interval `[minute, minute + 1 min)`.
- Primary keys are `uuid` generated with `gen_random_uuid()`, except `endpoint.id` (`integer` identity, because it repeats in every rollup row) and log tables (`bigint` identity).
- Enumerations are `text` with a `CHECK`, so adding a value is a cheap migration.
- Every tenant owned read filters by `tenant_id`, directly or through `service`. A row of another tenant is reported as 404, never 403.
- No extension is required.

## Entity relationship diagram

```mermaid
erDiagram
    TENANT ||--o{ APP_USER : has
    TENANT ||--o{ SERVICE : monitors
    APP_USER ||--o{ REFRESH_TOKEN : holds
    SERVICE ||--o{ INGEST_KEY : issues
    SERVICE ||--o{ ENDPOINT : exposes
    SERVICE ||--o{ INGEST_BATCH : receives
    SERVICE ||--o{ REQUEST_EVENT : receives
    SERVICE ||--o{ DIRTY_MINUTE : "needs rollup for"
    ENDPOINT ||--o{ METRIC_MINUTE : "is summarised in"
    SERVICE ||--o{ CLIENT_MINUTE : "is summarised in"
    ENDPOINT ||--o{ CLIENT_ROUTE_MINUTE : "is walked in"
    ENDPOINT ||--o{ ENDPOINT_CLIENT_RATE_DAY : "is sampled in"
    SERVICE ||--o{ BASELINE : has
    SERVICE ||--o{ MODEL_ARTIFACT : "is modelled by"
    SERVICE ||--o{ DETECTOR_THRESHOLD : tunes
    SERVICE ||--o{ INCIDENT : suffers
    SERVICE ||--o{ DETECTION : raises
    INCIDENT ||--o{ DETECTION : groups
    DETECTION ||--o{ DETECTION_EVIDENCE : "is supported by"
    INCIDENT ||--o| AI_REPORT : has
    SERVICE ||--o{ RATE_LIMIT_RECOMMENDATION : gets
    SERVICE ||--o{ SIMULATOR_RUN : replays

    SERVICE {
        uuid id PK
        uuid tenant_id FK
        text name
        text public_ref UK
        timestamptz learning_completed_at
        timestamptz detection_watermark
        timestamptz reeval_from
    }
    ENDPOINT {
        int id PK
        uuid service_id FK
        text method
        text route
        boolean is_sensitive
        boolean is_documented
        boolean is_public
        text auth_expectation
    }
    REQUEST_EVENT {
        uuid service_id
        int endpoint_id
        timestamptz ts "partition key"
        smallint status
        real latency_ms
        text client_key
        inet ip
    }
    METRIC_MINUTE {
        uuid service_id PK
        timestamptz minute PK
        int endpoint_id PK
        int request_count
        int count_5xx
        int_array latency_hist "64 buckets"
    }
    CLIENT_MINUTE {
        uuid service_id PK
        timestamptz minute PK
        text actor_kind PK
        text actor_key PK
        int request_count
        int delete_count
        bigint_array owner_keys
    }
    BASELINE {
        uuid service_id PK
        text subject_kind PK
        text subject_key PK
        text metric PK
        text scope PK
        smallint slot PK
        float median
        float mad
    }
    DETECTION {
        uuid id PK
        uuid service_id FK
        uuid incident_id FK
        text type
        text severity
        text status
        text dedup_key
        timestamptz ended_at
    }
    INCIDENT {
        uuid id PK
        uuid service_id FK
        text state
        text severity
        jsonb timeline
    }
```

## Identity and tenancy

```sql
CREATE TABLE tenant (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
  is_demo     boolean NOT NULL DEFAULT false,
  demo_reset_at timestamptz,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_tenant_demo ON tenant (is_demo) WHERE is_demo;

CREATE TABLE app_user (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id     uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
  email         text NOT NULL CHECK (email = lower(email) AND char_length(email) <= 254),
  display_name  text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 100),
  password_hash text NOT NULL,               -- Argon2id
  role          text NOT NULL CHECK (role IN ('ADMIN','ANALYST','VIEWER')),
  is_active     boolean NOT NULL DEFAULT true,
  last_login_at timestamptz,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_app_user_email UNIQUE (email)   -- one account per address, across tenants
);
CREATE INDEX ix_app_user_tenant ON app_user (tenant_id, created_at);

CREATE TABLE refresh_token (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  family_id  uuid NOT NULL,
  token_hash bytea NOT NULL UNIQUE,          -- SHA-256 of a 256 bit random token
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL,
  rotated_at timestamptz,
  revoked_at timestamptz
);
CREATE INDEX ix_refresh_token_family ON refresh_token (family_id);
CREATE INDEX ix_refresh_token_user ON refresh_token (user_id);
```

## Services, keys and endpoints

```sql
CREATE TABLE service (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id             uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
  name                  text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
  environment           text NOT NULL DEFAULT 'production'
                        CHECK (environment IN ('production','staging','development')),
  public_ref            text NOT NULL UNIQUE CHECK (public_ref ~ '^[a-z0-9]{12}$'),
  first_event_at        timestamptz,
  last_event_at         timestamptz,
  learning_completed_at timestamptz,
  detection_watermark   timestamptz,          -- last minute that detectors evaluated
  reeval_from           timestamptz,          -- earliest evaluated minute changed by late events
  created_at            timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT uq_service_name UNIQUE (tenant_id, name)
);

CREATE TABLE ingest_key (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id     uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  name           text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
  key_hash       bytea NOT NULL UNIQUE,      -- SHA-256 of the whole key
  display_prefix text NOT NULL,              -- 'agk_<public_ref>_<first 4 secret characters>'
  created_by     uuid REFERENCES app_user(id) ON DELETE SET NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  last_used_at   timestamptz,                -- written at most once a minute
  revoked_at     timestamptz
);
CREATE INDEX ix_ingest_key_service ON ingest_key (service_id, created_at);

CREATE TABLE endpoint (
  id                     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  service_id             uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  method                 text NOT NULL CHECK (method IN ('GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS')),
  route                  text NOT NULL CHECK (char_length(route) BETWEEN 1 AND 200),
  first_seen_at          timestamptz NOT NULL,
  last_seen_at           timestamptz NOT NULL,
  quiet_since            timestamptz,        -- last_seen_at before the most recent gap of one day or more
  resumed_at             timestamptz,        -- first event after that gap
  is_sensitive           boolean NOT NULL DEFAULT false,
  is_documented          boolean NOT NULL DEFAULT false,
  is_public              boolean NOT NULL DEFAULT false,  -- intended to answer without credentials
  auth_expectation       text NOT NULL DEFAULT 'UNKNOWN'
                         CHECK (auth_expectation IN ('UNKNOWN','REQUIRED','OPEN')),
  unauth_success_seen    boolean NOT NULL DEFAULT false,
  first_unauth_success_at timestamptz,
  last_unauth_success_at  timestamptz,
  CONSTRAINT uq_endpoint UNIQUE (service_id, method, route)
);
CREATE INDEX ix_endpoint_last_seen ON endpoint (service_id, last_seen_at DESC);
```

`route` is `__unmatched__` for requests that matched no route and `__other__` once a service has 500 distinct endpoints.

## Ingestion

```sql
CREATE TABLE ingest_batch (
  service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  batch_id     uuid NOT NULL,
  received_at  timestamptz NOT NULL,
  persisted_at timestamptz NOT NULL DEFAULT now(),
  event_count  integer NOT NULL CHECK (event_count BETWEEN 1 AND 500),
  sdk_name     text,
  sdk_version  text,
  PRIMARY KEY (service_id, batch_id)
);
CREATE INDEX ix_ingest_batch_received ON ingest_batch (received_at);

CREATE TABLE request_event (
  service_id          uuid NOT NULL,
  endpoint_id         integer NOT NULL,
  ts                  timestamptz NOT NULL,
  status              smallint NOT NULL CHECK (status BETWEEN 100 AND 599),
  latency_ms          real NOT NULL CHECK (latency_ms >= 0),
  response_bytes      bigint,
  client_key          text,
  ip                  inet,
  owner_key           bigint,        -- first 64 bits of SHA-256(owner_id), signed
  resource_key        bigint,        -- resource_hash read as a signed 64 bit integer
  resource_sequential boolean,
  credentials_present boolean NOT NULL,
  authenticated       boolean
) PARTITION BY RANGE (ts);
CREATE INDEX ix_request_event_service_ts ON request_event (service_id, ts);

-- One partition per UTC day, created by the application:
CREATE TABLE request_event_20260101 PARTITION OF request_event
  FOR VALUES FROM ('2026-01-01 00:00:00+00') TO ('2026-01-02 00:00:00+00');

CREATE TABLE dirty_minute (
  service_id uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  minute     timestamptz NOT NULL,
  marked_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (service_id, minute)
);

CREATE TABLE platform_minute (minute timestamptz PRIMARY KEY);
```

- `request_event` has no primary key and no foreign keys. It is written with `COPY`, read only by minute range, and removed by dropping partitions; each extra index would cost about as much as the row. A deleted service leaves orphan rows that disappear with retention.
- Partition names are `request_event_YYYYMMDD`. The maintenance job creates yesterday through three days ahead. `persist_batch` also calls `ensure_partition(day)` for each day in the batch (cached per process), so a missed job cannot lose data. There is no default partition.
- `platform_minute` records every minute in which the pipeline itself was running. Minutes without a row are gaps, not zero traffic.

## Rollups

```sql
CREATE TABLE metric_minute (
  service_id            uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  minute                timestamptz NOT NULL,
  endpoint_id           integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
  request_count         integer NOT NULL,
  count_2xx             integer NOT NULL,
  count_3xx             integer NOT NULL,
  count_4xx             integer NOT NULL,   -- every 4xx, including 401 and 403
  count_5xx             integer NOT NULL,
  count_401             integer NOT NULL,
  count_403             integer NOT NULL,
  count_404             integer NOT NULL,
  auth_failure_count    integer NOT NULL,
  auth_success_count    integer NOT NULL,   -- authenticated = true and status 2xx
  no_credential_count   integer NOT NULL,
  unauth_success_count  integer NOT NULL,   -- credentials absent and status 2xx
  latency_sum_ms        double precision NOT NULL,
  latency_max_ms        real NOT NULL,
  latency_p50_ms        real NOT NULL,      -- exact for this minute; never averaged
  latency_p95_ms        real NOT NULL,
  latency_p99_ms        real NOT NULL,
  latency_hist          integer[] NOT NULL CHECK (cardinality(latency_hist) = 64),
  response_bytes_sum    bigint NOT NULL,
  PRIMARY KEY (service_id, minute, endpoint_id)
);
CREATE INDEX ix_metric_minute_minute ON metric_minute USING brin (minute);

CREATE TABLE client_minute (
  service_id             uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  minute                 timestamptz NOT NULL,
  actor_kind             text NOT NULL CHECK (actor_kind IN ('CLIENT','IP')),
  actor_key              text NOT NULL,
  request_count          integer NOT NULL,
  success_count          integer NOT NULL,  -- 2xx
  error_count            integer NOT NULL,  -- 4xx and 5xx except 401
  auth_failure_count     integer NOT NULL,
  write_count            integer NOT NULL,  -- POST, PUT, PATCH, DELETE
  delete_count           integer NOT NULL,
  sensitive_write_count  integer NOT NULL,
  sensitive_delete_count integer NOT NULL,
  distinct_endpoints     integer NOT NULL,
  endpoint_ids           integer[] NOT NULL, -- at most 200
  distinct_owners        integer NOT NULL,
  owner_keys             bigint[] NOT NULL,  -- at most 200
  distinct_resources     integer NOT NULL,   -- largest value over the routes used in the minute
  seq_true               integer NOT NULL,
  seq_evaluated          integer NOT NULL,
  PRIMARY KEY (service_id, minute, actor_kind, actor_key)
);
CREATE INDEX ix_client_minute_actor ON client_minute (service_id, actor_kind, actor_key, minute);

CREATE TABLE client_route_minute (        -- only rows with distinct_resources >= 5
  service_id         uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  minute             timestamptz NOT NULL,
  actor_kind         text NOT NULL CHECK (actor_kind IN ('CLIENT','IP')),
  actor_key          text NOT NULL,
  endpoint_id        integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
  request_count      integer NOT NULL,
  distinct_resources integer NOT NULL,
  resource_keys      bigint[] NOT NULL,   -- at most 300
  not_found_count    integer NOT NULL,
  seq_true           integer NOT NULL,
  seq_evaluated      integer NOT NULL,
  PRIMARY KEY (service_id, minute, actor_kind, actor_key, endpoint_id)
);

CREATE TABLE endpoint_client_rate_day (
  service_id            uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  day                   date NOT NULL,
  endpoint_id           integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
  client_minutes        integer NOT NULL,   -- (client, minute) pairs with at least one request
  distinct_clients      integer NOT NULL,
  max_rate              integer NOT NULL,   -- largest requests per minute of one client
  rate_hist             integer[] NOT NULL CHECK (cardinality(rate_hist) = 64),
  PRIMARY KEY (service_id, day, endpoint_id)
);
```

Definitions used by every rollup:

- `auth_failure` is `authenticated IS FALSE OR status = 401`.
- A `CLIENT` actor row covers all events with a `client_key`. An `IP` actor row covers events with an `ip` that either have no `client_key` or are an `auth_failure`. IP rows are therefore a partial view used for unauthenticated abuse, and are never added to client rows.
- "Counts per method" need no column: an endpoint is a method and a route, so a method total is a `GROUP BY endpoint.method`.
- The sequential identifier score is `seq_true / seq_evaluated`, or 0 when nothing was evaluated.

### Latency histogram

Percentiles cannot be averaged, so each row carries a histogram whose buckets add. Bucket `i` (0 to 63) has the upper bound `2^(i/4)` ms:

```text
index(L) = clamp(ceil(4 * log2(max(L, 1)) - 1e-9), 0, 63)
```

Bucket 0 is `[0, 1]` ms, bucket 63 is everything above `2^(62/4)`, about 46.3 s. SQL arrays are one based: bucket `i` is `latency_hist[i + 1]`. To read quantile `q` from a summed histogram with total `N`: take `rank = q * N`, find the first bucket whose cumulative count reaches `rank`, and interpolate geometrically between its bounds (linearly in bucket 0), then cap at the maximum latency:

```text
lower = 2^((i-1)/4), upper = 2^(i/4), f = (rank - cumulative_before) / count_i
value = min(latency_max, lower * (upper / lower)^f)
```

A bucket is 19 percent wide, which bounds the relative error below the 46 s overflow bucket. Histograms are summed in SQL as `ARRAY[sum(latency_hist[1]), ..., sum(latency_hist[64])]`, generated in code. `rate_hist` uses the same buckets, applied to requests per minute.

## Baselines, thresholds and models

```sql
CREATE TABLE baseline (
  service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  subject_kind text NOT NULL CHECK (subject_kind IN ('SERVICE','ENDPOINT','CLIENT','PEERS')),
  subject_key  text NOT NULL,          -- '' for SERVICE and PEERS, endpoint id, or client key
  metric       text NOT NULL CHECK (metric IN (
                 'requests_5m','ratio_5xx_5m','ratio_4xx_5m','ln_p95_5m','ln_p99_5m',
                 'deletes_5m','writes_5m','auth_failures_5m','owners_15m','resources_5m')),
  scope        text NOT NULL CHECK (scope IN ('HOUR_OF_WEEK','HOUR_OF_DAY','ALL')),
  slot         smallint NOT NULL,      -- 0..167, 0..23, or 0
  sample_count integer NOT NULL,
  median       double precision NOT NULL,
  mad          double precision NOT NULL,
  p99          double precision NOT NULL,
  computed_at  timestamptz NOT NULL,
  is_seeded    boolean NOT NULL DEFAULT false,   -- synthetic history of the demo service
  PRIMARY KEY (service_id, subject_kind, subject_key, metric, scope, slot),
  CHECK ((scope = 'HOUR_OF_WEEK' AND slot BETWEEN 0 AND 167)
      OR (scope = 'HOUR_OF_DAY'  AND slot BETWEEN 0 AND 23)
      OR (scope = 'ALL'          AND slot = 0))
);

CREATE TABLE detector_threshold (
  service_id      uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  detector        text NOT NULL,
  manual_value    double precision,
  manual_set_at   timestamptz,
  fp_count        integer NOT NULL DEFAULT 0,
  effective_value double precision NOT NULL,
  updated_at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (service_id, detector)
);

CREATE TABLE model_artifact (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id      uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  trained_at      timestamptz NOT NULL,
  library_version text NOT NULL,             -- scikit-learn version; a mismatch forces a retrain
  row_count       integer NOT NULL,
  client_count    integer NOT NULL,
  score_q50       double precision NOT NULL,
  score_q999      double precision NOT NULL,
  feature_stats   jsonb NOT NULL,            -- median and MAD per feature, for explanations
  payload         bytea NOT NULL,            -- gzip of the pickled estimator
  payload_hmac    bytea NOT NULL,            -- HMAC-SHA256, checked before unpickling
  CONSTRAINT uq_model UNIQUE (service_id, trained_at)
);
```

Slot for `HOUR_OF_WEEK` is `(isodow - 1) * 24 + hour` in UTC, so Monday 00:00 is 0. Only the two newest models per service are kept.

## Detections, incidents and reports

```sql
CREATE TABLE incident (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id        uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
  service_id       uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  number           bigint GENERATED ALWAYS AS IDENTITY,
  title            text NOT NULL,
  severity         text NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
  state            text NOT NULL CHECK (state IN ('ACTIVE','CLOSED','DISMISSED')),
  started_at       timestamptz NOT NULL,     -- earliest onset of its detections
  last_activity_at timestamptz NOT NULL,     -- latest firing window end of its detections
  closed_at        timestamptz,
  first_degraded_endpoint_id integer REFERENCES endpoint(id) ON DELETE SET NULL,
  timeline         jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  CHECK ((state = 'ACTIVE') = (closed_at IS NULL))
);
CREATE UNIQUE INDEX uq_incident_active ON incident (service_id) WHERE state = 'ACTIVE';
CREATE INDEX ix_incident_tenant ON incident (tenant_id, started_at DESC);
CREATE INDEX ix_incident_service ON incident (service_id, started_at DESC);

CREATE TABLE detection (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id         uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
  service_id        uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  incident_id       uuid REFERENCES incident(id) ON DELETE SET NULL,
  type              text NOT NULL CHECK (type IN (
                      'TRAFFIC_SPIKE','TRAFFIC_DROP','ERROR_SPIKE','LATENCY_DRIFT',
                      'AUTH_FAILURE_BURST','DESTRUCTIVE_BURST','CROSS_TENANT_ACCESS','ENUMERATION',
                      'UNAUTHENTICATED_SUCCESS','NEW_ENDPOINT','QUIET_ENDPOINT','BEHAVIOURAL_OUTLIER')),
  variant           text NOT NULL DEFAULT '',   -- '5xx', '4xx', 'delete', 'write' or empty
  subject_kind      text NOT NULL CHECK (subject_kind IN ('SERVICE','ENDPOINT','CLIENT','IP')),
  subject_key       text NOT NULL,              -- '' for SERVICE
  endpoint_id       integer REFERENCES endpoint(id) ON DELETE CASCADE,
  dedup_key         text NOT NULL,              -- type|variant|subject_kind|subject_key|endpoint_id
  severity          text NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
  status            text NOT NULL DEFAULT 'OPEN'
                    CHECK (status IN ('OPEN','ACKNOWLEDGED','FALSE_POSITIVE','RESOLVED')),
  resolution_reason text CHECK (resolution_reason IN ('USER','LATE_DATA')),
  title             text NOT NULL,
  metric            text NOT NULL,
  unit              text NOT NULL CHECK (unit IN ('requests','ratio','ms','count','days','score')),
  observed_value    double precision NOT NULL,  -- value of the most extreme firing window
  expected_low      double precision,
  expected_high     double precision,
  score             double precision,           -- robust z or normalised model score
  threshold_value   double precision NOT NULL,
  baseline_scope    text CHECK (baseline_scope IN ('HOUR_OF_WEEK','HOUR_OF_DAY','ALL')),
  window_minutes    smallint NOT NULL,
  onset_at          timestamptz NOT NULL,
  first_window_end  timestamptz NOT NULL,
  last_window_end   timestamptz NOT NULL,
  detected_at       timestamptz NOT NULL,       -- clock time of the evaluation that created it
  ended_at          timestamptz,                -- set when the episode is over
  triaged_by        uuid REFERENCES app_user(id) ON DELETE SET NULL,
  triaged_at        timestamptz,
  triage_note       text CHECK (char_length(triage_note) <= 1000),
  created_at        timestamptz NOT NULL DEFAULT now(),
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX uq_detection_live ON detection (service_id, dedup_key) WHERE ended_at IS NULL;
CREATE INDEX ix_detection_tenant ON detection (tenant_id, detected_at DESC);
CREATE INDEX ix_detection_service ON detection (service_id, detected_at DESC);
CREATE INDEX ix_detection_incident ON detection (incident_id);
CREATE INDEX ix_detection_fp ON detection (service_id, type, triaged_at) WHERE status = 'FALSE_POSITIVE';

CREATE TABLE detection_evidence (
  detection_id  uuid NOT NULL REFERENCES detection(id) ON DELETE CASCADE,
  window_end    timestamptz NOT NULL,
  observed      double precision NOT NULL,
  expected_low  double precision,
  expected_high double precision,
  score         double precision,
  rows          jsonb NOT NULL,               -- supporting rollup rows, at most 20
  PRIMARY KEY (detection_id, window_end)
);

CREATE TABLE ai_report (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  incident_id    uuid NOT NULL UNIQUE REFERENCES incident(id) ON DELETE CASCADE,
  source         text NOT NULL CHECK (source IN ('LLM','TEMPLATE')),
  fallback_reason text CHECK (fallback_reason IN
                   ('NOT_CONFIGURED','TIMEOUT','PROVIDER_ERROR','INVALID_OUTPUT','RATE_LIMITED')),
  provider       text,
  model          text,
  prompt_version text NOT NULL,
  input_hash     bytea NOT NULL,
  content        jsonb NOT NULL,
  evidence       jsonb NOT NULL,              -- the numbered evidence that content refers to
  generated_at   timestamptz NOT NULL,
  generated_by   uuid REFERENCES app_user(id) ON DELETE SET NULL,
  CHECK ((source = 'TEMPLATE') = (fallback_reason IS NOT NULL))
);

CREATE TABLE ai_cache (
  input_hash bytea PRIMARY KEY,               -- purpose, prompt version, model and input
  purpose    text NOT NULL,
  content    jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ai_requests (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  tenant_id     uuid REFERENCES tenant(id) ON DELETE SET NULL,
  purpose       text NOT NULL CHECK (purpose IN ('INCIDENT_REPORT','RATE_LIMIT_EXPLANATION')),
  provider      text NOT NULL,
  model         text NOT NULL,
  attempt       smallint NOT NULL,
  latency_ms    integer NOT NULL,
  success       boolean NOT NULL,
  error_code    text,
  input_tokens  integer,
  output_tokens integer,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_ai_requests_created ON ai_requests (created_at);
```

## Recommendations, simulator and jobs

```sql
CREATE TABLE rate_limit_recommendation (
  id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id           uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  subject_kind         text NOT NULL CHECK (subject_kind IN ('ENDPOINT','CLIENT')),
  subject_key          text NOT NULL,
  endpoint_id          integer REFERENCES endpoint(id) ON DELETE CASCADE,
  limit_per_minute     integer NOT NULL CHECK (limit_per_minute >= 10),
  burst                integer NOT NULL CHECK (burst >= 5),
  p50_per_minute       double precision NOT NULL,
  p995_per_minute      double precision NOT NULL,
  max_per_minute       double precision NOT NULL,
  headroom             double precision NOT NULL,
  client_minutes       integer NOT NULL,
  distinct_clients     integer NOT NULL,
  days_covered         smallint NOT NULL,
  affected_client_minutes integer NOT NULL,   -- observed client minutes above the limit
  confidence           text NOT NULL CHECK (confidence IN ('LOW','MEDIUM','HIGH')),
  explanation          text NOT NULL,
  explanation_source   text NOT NULL CHECK (explanation_source IN ('LLM','TEMPLATE')),
  computed_at          timestamptz NOT NULL,
  CONSTRAINT uq_recommendation UNIQUE (service_id, subject_kind, subject_key)
);

CREATE TABLE simulator_run (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
  scenario     text NOT NULL,
  seed         integer NOT NULL,
  state        text NOT NULL CHECK (state IN ('RUNNING','COMPLETED','CANCELLED')),
  started_by   uuid REFERENCES app_user(id) ON DELETE SET NULL,
  started_at   timestamptz NOT NULL,
  ends_at      timestamptz NOT NULL,
  generated_until timestamptz NOT NULL,       -- progress marker for the demo tick
  expected     jsonb NOT NULL                 -- the labels of the scenario
);
CREATE UNIQUE INDEX uq_simulator_running ON simulator_run (service_id) WHERE state = 'RUNNING';
CREATE INDEX ix_simulator_run_started ON simulator_run (service_id, started_at DESC);

CREATE TABLE job_run (
  name            text PRIMARY KEY,
  last_started_at timestamptz,
  last_success_at timestamptz,
  last_error      text
);
```

## Retention and size

| Data | Retention | Variable | Mechanism |
|---|---|---|---|
| `request_event` | 3 days (today and the two days before) | `RAW_RETENTION_DAYS`, minimum 2 | drop partition |
| `metric_minute`, `endpoint_client_rate_day` | 14 days | `ROLLUP_RETENTION_DAYS`, 7 to 28 | delete in chunks of 5,000 |
| `client_minute`, `client_route_minute` | 7 days | `CLIENT_RETENTION_DAYS`, 2 to 14 | delete in chunks |
| `ingest_batch` | 48 hours | fixed; must exceed the 24 hour event age limit | delete |
| `platform_minute` | same as `metric_minute` | | delete |
| `baseline` | rows computed more than 28 days ago | fixed | delete |
| Closed incidents, ended detections | 90 days | `INCIDENT_RETENTION_DAYS` | delete |
| `ai_requests`, `ai_cache` | 30 days | fixed | delete |
| Expired refresh tokens | 7 days after expiry | fixed | delete |

The minimum raw retention of two days is a correctness rule, not a preference: an event may arrive up to 24 hours late, and its minute is recomputed from raw rows, which must therefore still exist.

Planning estimate for the demo service (12 endpoints, 24 clients, about 2 requests per second, running all day; sizes are calculated from column widths, not measured):

| Data | Rows | Approximate size |
|---|---|---|
| Raw events, 3 days | 520,000 | 90 MB including the index |
| `metric_minute`, 14 days | 242,000 | 120 MB |
| `client_minute`, 7 days | 240,000 | 80 MB |
| Everything else | | under 30 MB |

Neon's free plan allows 1 GB per project (checked December 2026). A daily check compares `pg_database_size` with `STORAGE_SOFT_LIMIT_MB` (default 700). Above it, raw retention drops to two days and a warning is logged; above 90 percent of `STORAGE_HARD_LIMIT_MB` (default 1000) ingestion answers 503 with the problem type `storage-limit`, because a full database would also break logins.
