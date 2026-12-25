"""Recommendations, simulator runs and job records"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

STATEMENTS = (
    """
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
      affected_client_minutes integer NOT NULL,
      confidence           text NOT NULL CHECK (confidence IN ('LOW','MEDIUM','HIGH')),
      explanation          text NOT NULL,
      explanation_source   text NOT NULL CHECK (explanation_source IN ('LLM','TEMPLATE')),
      computed_at          timestamptz NOT NULL,
      CONSTRAINT uq_recommendation UNIQUE (service_id, subject_kind, subject_key)
    )
    """,
    """
    CREATE TABLE simulator_run (
      id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      service_id   uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      scenario     text NOT NULL,
      seed         integer NOT NULL,
      state        text NOT NULL CHECK (state IN ('RUNNING','COMPLETED','CANCELLED')),
      started_by   uuid REFERENCES app_user(id) ON DELETE SET NULL,
      started_at   timestamptz NOT NULL,
      ends_at      timestamptz NOT NULL,
      generated_until timestamptz NOT NULL,
      expected     jsonb NOT NULL
    )
    """,
    """
    CREATE UNIQUE INDEX uq_simulator_running ON simulator_run (service_id) WHERE state = 'RUNNING'
    """,
    """
    CREATE INDEX ix_simulator_run_started ON simulator_run (service_id, started_at DESC)
    """,
    """
    CREATE TABLE job_run (
      name            text PRIMARY KEY,
      last_started_at timestamptz,
      last_success_at timestamptz,
      last_error      text
    )
    """,
)

TABLES = ("job_run", "simulator_run", "rate_limit_recommendation")


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
