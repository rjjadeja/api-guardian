from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5

SEED = 7
SERVICE_NAME = "Invoicing API"
LIVE_SERVICE_NAME = "Invoicing API (compose)"
TENANT_NAME = "Demo workspace"
USER_NAME = "Demo analyst"
TENANT_ID = uuid5(NAMESPACE_URL, "https://api-guardian.dev/demo/tenant")
SERVICE_ID = uuid5(NAMESPACE_URL, "https://api-guardian.dev/demo/service")
LIVE_SERVICE_ID = uuid5(NAMESPACE_URL, "https://api-guardian.dev/demo/live-service")
PARTNER_SERVICE_ID = uuid5(NAMESPACE_URL, "https://api-guardian.dev/demo/partner-service")
POSITION_KEY = "ag:demo:generated_until"
LOCK = "demo"
