"""Baselines, models, detections, incidents and reports"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STATEMENTS = (
    """
    CREATE TABLE baseline (
      service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      subject_kind text NOT NULL CHECK (subject_kind IN ('SERVICE','ENDPOINT','CLIENT','PEERS')),
      subject_key  text NOT NULL,
      metric       text NOT NULL CHECK (metric IN (
                     'requests_5m','ratio_5xx_5m','ratio_4xx_5m','ln_p95_5m','ln_p99_5m',
                     'deletes_5m','writes_5m','auth_failures_5m','owners_15m','resources_5m')),
      scope        text NOT NULL CHECK (scope IN ('HOUR_OF_WEEK','HOUR_OF_DAY','ALL')),
      slot         smallint NOT NULL,
      sample_count integer NOT NULL,
      median       double precision NOT NULL,
      mad          double precision NOT NULL,
      p99          double precision NOT NULL,
      computed_at  timestamptz NOT NULL,
      is_seeded    boolean NOT NULL DEFAULT false,
      PRIMARY KEY (service_id, subject_kind, subject_key, metric, scope, slot),
      CHECK ((scope = 'HOUR_OF_WEEK' AND slot BETWEEN 0 AND 167)
          OR (scope = 'HOUR_OF_DAY'  AND slot BETWEEN 0 AND 23)
          OR (scope = 'ALL'          AND slot = 0))
    )
    """,
    """
    CREATE TABLE detector_threshold (
      service_id      uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      detector        text NOT NULL,
      manual_value    double precision,
      manual_set_at   timestamptz,
      fp_count        integer NOT NULL DEFAULT 0,
      effective_value double precision NOT NULL,
      updated_at      timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (service_id, detector)
    )
    """,
    """
    CREATE TABLE model_artifact (
      id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      service_id      uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      trained_at      timestamptz NOT NULL,
      library_version text NOT NULL,
      row_count       integer NOT NULL,
      client_count    integer NOT NULL,
      score_q50       double precision NOT NULL,
      score_q999      double precision NOT NULL,
      feature_stats   jsonb NOT NULL,
      payload         bytea NOT NULL,
      payload_hmac    bytea NOT NULL,
      CONSTRAINT uq_model UNIQUE (service_id, trained_at)
    )
    """,
    """
    CREATE TABLE incident (
      id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id        uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
      service_id       uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      number           bigint GENERATED ALWAYS AS IDENTITY,
      title            text NOT NULL,
      severity         text NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
      state            text NOT NULL CHECK (state IN ('ACTIVE','CLOSED','DISMISSED')),
      started_at       timestamptz NOT NULL,
      last_activity_at timestamptz NOT NULL,
      closed_at        timestamptz,
      first_degraded_endpoint_id integer REFERENCES endpoint(id) ON DELETE SET NULL,
      timeline         jsonb NOT NULL DEFAULT '[]'::jsonb,
      created_at       timestamptz NOT NULL DEFAULT now(),
      updated_at       timestamptz NOT NULL DEFAULT now(),
      CHECK ((state = 'ACTIVE') = (closed_at IS NULL))
    )
    """,
    """
    CREATE UNIQUE INDEX uq_incident_active ON incident (service_id) WHERE state = 'ACTIVE'
    """,
    """
    CREATE INDEX ix_incident_tenant ON incident (tenant_id, started_at DESC)
    """,
    """
    CREATE INDEX ix_incident_service ON incident (service_id, started_at DESC)
    """,
    """
    CREATE TABLE detection (
      id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id         uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
      service_id        uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      incident_id       uuid REFERENCES incident(id) ON DELETE SET NULL,
      type              text NOT NULL CHECK (type IN (
                          'TRAFFIC_SPIKE','TRAFFIC_DROP','ERROR_SPIKE','LATENCY_DRIFT',
                          'AUTH_FAILURE_BURST','DESTRUCTIVE_BURST','CROSS_TENANT_ACCESS','ENUMERATION',
                          'UNAUTHENTICATED_SUCCESS','NEW_ENDPOINT','QUIET_ENDPOINT','BEHAVIOURAL_OUTLIER')),
      variant           text NOT NULL DEFAULT '',
      subject_kind      text NOT NULL CHECK (subject_kind IN ('SERVICE','ENDPOINT','CLIENT','IP')),
      subject_key       text NOT NULL,
      endpoint_id       integer REFERENCES endpoint(id) ON DELETE CASCADE,
      dedup_key         text NOT NULL,
      severity          text NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
      status            text NOT NULL DEFAULT 'OPEN'
                        CHECK (status IN ('OPEN','ACKNOWLEDGED','FALSE_POSITIVE','RESOLVED')),
      resolution_reason text CHECK (resolution_reason IN ('USER','LATE_DATA')),
      title             text NOT NULL,
      metric            text NOT NULL,
      unit              text NOT NULL CHECK (unit IN ('requests','ratio','ms','count','days','score')),
      observed_value    double precision NOT NULL,
      expected_low      double precision,
      expected_high     double precision,
      score             double precision,
      threshold_value   double precision NOT NULL,
      baseline_scope    text CHECK (baseline_scope IN ('HOUR_OF_WEEK','HOUR_OF_DAY','ALL')),
      window_minutes    smallint NOT NULL,
      onset_at          timestamptz NOT NULL,
      first_window_end  timestamptz NOT NULL,
      last_window_end   timestamptz NOT NULL,
      detected_at       timestamptz NOT NULL,
      ended_at          timestamptz,
      triaged_by        uuid REFERENCES app_user(id) ON DELETE SET NULL,
      triaged_at        timestamptz,
      triage_note       text CHECK (char_length(triage_note) <= 1000),
      created_at        timestamptz NOT NULL DEFAULT now(),
      updated_at        timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE UNIQUE INDEX uq_detection_live ON detection (service_id, dedup_key) WHERE ended_at IS NULL
    """,
    """
    CREATE INDEX ix_detection_tenant ON detection (tenant_id, detected_at DESC)
    """,
    """
    CREATE INDEX ix_detection_service ON detection (service_id, detected_at DESC)
    """,
    """
    CREATE INDEX ix_detection_incident ON detection (incident_id)
    """,
    """
    CREATE INDEX ix_detection_fp ON detection (service_id, type, triaged_at) WHERE status = 'FALSE_POSITIVE'
    """,
    """
    CREATE TABLE detection_evidence (
      detection_id  uuid NOT NULL REFERENCES detection(id) ON DELETE CASCADE,
      window_end    timestamptz NOT NULL,
      observed      double precision NOT NULL,
      expected_low  double precision,
      expected_high double precision,
      score         double precision,
      rows          jsonb NOT NULL,
      PRIMARY KEY (detection_id, window_end)
    )
    """,
    """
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
      evidence       jsonb NOT NULL,
      generated_at   timestamptz NOT NULL,
      generated_by   uuid REFERENCES app_user(id) ON DELETE SET NULL,
      CHECK ((source = 'TEMPLATE') = (fallback_reason IS NOT NULL))
    )
    """,
    """
    CREATE TABLE ai_cache (
      input_hash bytea PRIMARY KEY,
      purpose    text NOT NULL,
      content    jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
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
    )
    """,
    """
    CREATE INDEX ix_ai_requests_created ON ai_requests (created_at)
    """,
)

TABLES = (
    "ai_requests",
    "ai_cache",
    "ai_report",
    "detection_evidence",
    "detection",
    "incident",
    "model_artifact",
    "detector_threshold",
    "baseline",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
