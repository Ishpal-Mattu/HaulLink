"""Claim lifecycle: claim, pick up, deliver, cancel.

JSON callers get JSON. Browsers (the buttons on the load page) are sent back to the
load page with a success message. If something goes wrong (for example another carrier
won the race), the browser sees the error page (see app/api/errors.py).
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from app.api.deps import authenticated, require_carrier, service
from app.security.principal import Principal
from app.web.rendering import redirect, render, wants_html

router = APIRouter(tags=["claims"])


@router.post("/loads/{load_id}/claims", status_code=201)
def claim_load(request: Request, response: Response, load_id: UUID,
               idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
               user: Principal = Depends(require_carrier)):
    """Send the same Idempotency-Key again (a retry) and you get the same claim back
    with 200, instead of a second claim."""

    
    claim, replayed = service.claim_load(user, str(load_id), idempotency_key)
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=claimed")
    if replayed:
        response.status_code = 200
    return claim


@router.get("/loads/{load_id}/claim")
def get_claim(request: Request, load_id: UUID, user: Principal = Depends(authenticated)):
    claim = service.get_claim(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}")              # the load page shows the status
    return claim


@router.post("/loads/{load_id}/claims/pickup")
def pick_up(request: Request, load_id: UUID, user: Principal = Depends(authenticated)):
    load = service.pick_up(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=picked_up")
    return load


@router.post("/loads/{load_id}/claims/deliver")
def deliver(request: Request, load_id: UUID, user: Principal = Depends(authenticated)):
    load = service.deliver(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=delivered")
    return load


@router.post("/loads/{load_id}/cancel")
def cancel(request: Request, load_id: UUID, user: Principal = Depends(authenticated)):
    load = service.cancel(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=canceled")
    return load


@router.get("/carriers/{carrier_id}/claims")
def list_carrier_claims(request: Request, carrier_id: UUID, user: Principal = Depends(authenticated)):
    claims = service.list_carrier_claims(user, str(carrier_id))     # 403 unless it is you
    if wants_html(request):
        return render(request, "carrier_claims.html", {"title": "My claims", "claims": claims})
    return claims
