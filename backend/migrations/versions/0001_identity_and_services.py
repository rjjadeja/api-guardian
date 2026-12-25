"""Tenants, users, services, keys and endpoints"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

STATEMENTS = (
    """
    CREATE TABLE tenant (
      id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 100),
      is_demo     boolean NOT NULL DEFAULT false,
      demo_reset_at timestamptz,
      created_at  timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE UNIQUE INDEX uq_tenant_demo ON tenant (is_demo) WHERE is_demo
    """,
    """
    CREATE TABLE app_user (
      id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      tenant_id     uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
      email         text NOT NULL CHECK (email = lower(email) AND char_length(email) <= 254),
      display_name  text NOT NULL CHECK (char_length(display_name) BETWEEN 1 AND 100),
      password_hash text NOT NULL,
      role          text NOT NULL CHECK (role IN ('ADMIN','ANALYST','VIEWER')),
      is_active     boolean NOT NULL DEFAULT true,
      last_login_at timestamptz,
      created_at    timestamptz NOT NULL DEFAULT now(),
      CONSTRAINT uq_app_user_email UNIQUE (email)
    )
    """,
    """
    CREATE INDEX ix_app_user_tenant ON app_user (tenant_id, created_at)
    """,
    """
    CREATE TABLE refresh_token (
      id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      user_id    uuid NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
      family_id  uuid NOT NULL,
      token_hash bytea NOT NULL UNIQUE,
      created_at timestamptz NOT NULL DEFAULT now(),
      expires_at timestamptz NOT NULL,
      rotated_at timestamptz,
      revoked_at timestamptz
    )
    """,
    """
    CREATE INDEX ix_refresh_token_family ON refresh_token (family_id)
    """,
    """
    CREATE INDEX ix_refresh_token_user ON refresh_token (user_id)
    """,
    """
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
      detection_watermark   timestamptz,
      reeval_from           timestamptz,
      created_at            timestamptz NOT NULL DEFAULT now(),
      CONSTRAINT uq_service_name UNIQUE (tenant_id, name)
    )
    """,
    """
    CREATE TABLE ingest_key (
      id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
      service_id     uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      name           text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
      key_hash       bytea NOT NULL UNIQUE,
      display_prefix text NOT NULL,
      created_by     uuid REFERENCES app_user(id) ON DELETE SET NULL,
      created_at     timestamptz NOT NULL DEFAULT now(),
      last_used_at   timestamptz,
      revoked_at     timestamptz
    )
    """,
    """
    CREATE INDEX ix_ingest_key_service ON ingest_key (service_id, created_at)
    """,
    """
    CREATE TABLE endpoint (
      id                     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      service_id             uuid NOT NULL REFERENCES service(id) ON DELETE CASCADE,
      method                 text NOT NULL CHECK (method IN ('GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS')),
      route                  text NOT NULL CHECK (char_length(route) BETWEEN 1 AND 200),
      first_seen_at          timestamptz NOT NULL,
      last_seen_at           timestamptz NOT NULL,
      quiet_since            timestamptz,
      resumed_at             timestamptz,
      is_sensitive           boolean NOT NULL DEFAULT false,
      is_documented          boolean NOT NULL DEFAULT false,
      is_public              boolean NOT NULL DEFAULT false,
      auth_expectation       text NOT NULL DEFAULT 'UNKNOWN'
                             CHECK (auth_expectation IN ('UNKNOWN','REQUIRED','OPEN')),
      unauth_success_seen    boolean NOT NULL DEFAULT false,
      first_unauth_success_at timestamptz,
      last_unauth_success_at  timestamptz,
      CONSTRAINT uq_endpoint UNIQUE (service_id, method, route)
    )
    """,
    """
    CREATE INDEX ix_endpoint_last_seen ON endpoint (service_id, last_seen_at DESC)
    """,
)

TABLES = ("endpoint", "ingest_key", "service", "refresh_token", "app_user", "tenant")


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
