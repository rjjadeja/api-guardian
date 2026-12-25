"""Routes of the simulated invoicing API."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    median_ms: float = 40.0
    spread: float = 0.4
    share: float = 0.0
    public: bool = False
    sensitive: bool = False
    has_id: bool = False

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"


ACTIVE_ROUTES = (
    Route("GET", "/health", 2, 0.3, public=True),
    Route("POST", "/auth/login", 160, 0.3, public=True),
    Route("GET", "/invoices", 55, 0.45, share=0.22),
    Route("GET", "/invoices/{id}", 28, 0.4, share=0.23, has_id=True),
    Route("POST", "/invoices", 85, 0.4, share=0.08),
    Route("PATCH", "/invoices/{id}", 70, 0.4, share=0.06, has_id=True),
    Route("DELETE", "/invoices/{id}", 45, 0.35, share=0.006, sensitive=True, has_id=True),
    Route("GET", "/customers", 48, 0.45, share=0.10),
    Route("GET", "/customers/{id}", 25, 0.4, share=0.13, has_id=True),
    Route("GET", "/payments", 60, 0.45, share=0.08),
    Route("POST", "/payments", 140, 0.4, share=0.05),
    Route("GET", "/reports/summary", 220, 0.5, share=0.04),
)
UNMATCHED = Route("GET", "__unmatched__", 3, 0.3)
DORMANT = Route("GET", "/exports/legacy", 300, 0.4)
_SHADOW_NAMES = (
    "debug", "metrics-dump", "backup", "test-hook", "admin-preview", "cache-flush", "trace", "beta-search",
    "bulk-import", "raw-query", "feature-flags", "replay", "session-list", "queue-stats", "config",
    "health-detail", "ledger-export", "sandbox", "user-lookup", "legacy-sync",
)  # fmt: skip
SHADOW_ROUTES = tuple(Route("GET", f"/internal/{name}", 35, 0.4) for name in _SHADOW_NAMES)

ROUTES = (*ACTIVE_ROUTES, UNMATCHED, DORMANT, *SHADOW_ROUTES)

HEALTH, LOGIN, LIST_INVOICES, GET_INVOICE, CREATE_INVOICE, PATCH_INVOICE, DELETE_INVOICE = range(7)
LIST_CUSTOMERS, GET_CUSTOMER, LIST_PAYMENTS, CREATE_PAYMENT, REPORT = range(7, 12)
UNMATCHED_INDEX = len(ACTIVE_ROUTES)
DORMANT_INDEX = UNMATCHED_INDEX + 1
SHADOW_BASE = DORMANT_INDEX + 1
