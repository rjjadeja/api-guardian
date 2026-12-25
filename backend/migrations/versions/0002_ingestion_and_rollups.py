"""Batch ledger, partitioned events and minute rollups"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

STATEMENTS = (
    """
    CREATE TABLE ingest_batch (
      service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      batch_id     uuid NOT NULL,
      received_at  timestamptz NOT NULL,
      persisted_at timestamptz NOT NULL DEFAULT now(),
      event_count  integer NOT NULL CHECK (event_count BETWEEN 1 AND 500),
      sdk_name     text,
      sdk_version  text,
      PRIMARY KEY (service_id, batch_id)
    )
    """,
    """
    CREATE INDEX ix_ingest_batch_received ON ingest_batch (received_at)
    """,
    """
    CREATE TABLE request_event (
      service_id          uuid NOT NULL,
      endpoint_id         integer NOT NULL,
      ts                  timestamptz NOT NULL,
      status              smallint NOT NULL CHECK (status BETWEEN 100 AND 599),
      latency_ms          real NOT NULL CHECK (latency_ms >= 0),
      response_bytes      bigint,
      client_key          text,
      ip                  inet,
      owner_key           bigint,
      resource_key        bigint,
      resource_sequential boolean,
      credentials_present boolean NOT NULL,
      authenticated       boolean
    ) PARTITION BY RANGE (ts)
    """,
    """
    CREATE INDEX ix_request_event_service_ts ON request_event (service_id, ts)
    """,
    """
    CREATE TABLE dirty_minute (
      service_id uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      minute     timestamptz NOT NULL,
      marked_at  timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (service_id, minute)
    )
    """,
    """
    CREATE TABLE platform_minute (minute timestamptz PRIMARY KEY)
    """,
    """
    CREATE TABLE metric_minute (
      service_id            uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      minute                timestamptz NOT NULL,
      endpoint_id           integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
      request_count         integer NOT NULL,
      count_2xx             integer NOT NULL,
      count_3xx             integer NOT NULL,
      count_4xx             integer NOT NULL,
      count_5xx             integer NOT NULL,
      count_401             integer NOT NULL,
      count_403             integer NOT NULL,
      count_404             integer NOT NULL,
      auth_failure_count    integer NOT NULL,
      auth_success_count    integer NOT NULL,
      no_credential_count   integer NOT NULL,
      unauth_success_count  integer NOT NULL,
      latency_sum_ms        double precision NOT NULL,
      latency_max_ms        real NOT NULL,
      latency_p50_ms        real NOT NULL,
      latency_p95_ms        real NOT NULL,
      latency_p99_ms        real NOT NULL,
      latency_hist          integer[] NOT NULL CHECK (cardinality(latency_hist) = 64),
      response_bytes_sum    bigint NOT NULL,
      PRIMARY KEY (service_id, minute, endpoint_id)
    )
    """,
    """
    CREATE INDEX ix_metric_minute_minute ON metric_minute USING brin (minute)
    """,
    """
    CREATE TABLE client_minute (
      service_id             uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      minute                 timestamptz NOT NULL,
      actor_kind             text NOT NULL CHECK (actor_kind IN ('CLIENT','IP')),
      actor_key              text NOT NULL,
      request_count          integer NOT NULL,
      success_count          integer NOT NULL,
      error_count            integer NOT NULL,
      auth_failure_count     integer NOT NULL,
      write_count            integer NOT NULL,
      delete_count           integer NOT NULL,
      sensitive_write_count  integer NOT NULL,
      sensitive_delete_count integer NOT NULL,
      distinct_endpoints     integer NOT NULL,
      endpoint_ids           integer[] NOT NULL,
      distinct_owners        integer NOT NULL,
      owner_keys             bigint[] NOT NULL,
      distinct_resources     integer NOT NULL,
      seq_true               integer NOT NULL,
      seq_evaluated          integer NOT NULL,
      PRIMARY KEY (service_id, minute, actor_kind, actor_key)
    )
    """,
    """
    CREATE INDEX ix_client_minute_actor ON client_minute (service_id, actor_kind, actor_key, minute)
    """,
    """
    CREATE TABLE client_route_minute (
      service_id         uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      minute             timestamptz NOT NULL,
      actor_kind         text NOT NULL CHECK (actor_kind IN ('CLIENT','IP')),
      actor_key          text NOT NULL,
      endpoint_id        integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
      request_count      integer NOT NULL,
      distinct_resources integer NOT NULL,
      resource_keys      bigint[] NOT NULL,
      not_found_count    integer NOT NULL,
      seq_true           integer NOT NULL,
      seq_evaluated      integer NOT NULL,
      PRIMARY KEY (service_id, minute, actor_kind, actor_key, endpoint_id)
    )
    """,
    """
    CREATE TABLE endpoint_client_rate_day (
      service_id            uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      day                   date NOT NULL,
      endpoint_id           integer NOT NULL REFERENCES endpoint(id) ON DELETE CASCADE,
      client_minutes        integer NOT NULL,
      distinct_clients      integer NOT NULL,
      max_rate              integer NOT NULL,
      rate_hist             integer[] NOT NULL CHECK (cardinality(rate_hist) = 64),
      PRIMARY KEY (service_id, day, endpoint_id)
    )
    """,
)

TABLES = (
    "endpoint_client_rate_day",
    "client_route_minute",
    "client_minute",
    "metric_minute",
    "platform_minute",
    "dirty_minute",
    "request_event",
    "ingest_batch",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
