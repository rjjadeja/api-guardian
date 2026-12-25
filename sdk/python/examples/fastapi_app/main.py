"""A small invoicing API that reports to API Guardian."""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException, Request

# Added for API Guardian (1 of 2)
from apiguardian import GuardianMiddleware

app = FastAPI(title="Sample invoices")

# Added for API Guardian (2 of 2). The key comes from API_GUARDIAN_KEY.
app.add_middleware(
    GuardianMiddleware,
    client_id=lambda request: getattr(request.state, "user", None),
    owner_id=lambda request: getattr(request.state, "owner", None),
)

TOKENS = {"demo-token-anna": "anna", "demo-token-ben": "ben"}
INVOICES: dict[int, dict[str, object]] = {
    number: {"id": number, "owner": "anna" if number % 2 else "ben", "total": number * 10}
    for number in range(1, 51)
}


def sign_in(request: Request, authorization: str) -> str:
    user = TOKENS.get(authorization.removeprefix("Bearer "))
    if user is None:
        raise HTTPException(401, "Unknown token")
    request.state.user = user
    return user


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/invoices/{invoice_id}")
def read_invoice(
    request: Request, invoice_id: int, authorization: str = Header("")
) -> dict[str, object]:
    sign_in(request, authorization)
    invoice = INVOICES.get(invoice_id)
    if invoice is None:
        raise HTTPException(404, "No such invoice")
    request.state.owner = invoice["owner"]
    return invoice


@app.delete("/invoices/{invoice_id}", status_code=204)
def delete_invoice(request: Request, invoice_id: int, authorization: str = Header("")) -> None:
    sign_in(request, authorization)
    if INVOICES.pop(invoice_id, None) is None:
        raise HTTPException(404, "No such invoice")
