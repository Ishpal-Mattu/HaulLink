"""Claim lifecycle: claim, pick up, deliver, cancel.
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Header, Request, Response

from app.api.deps import authenticated, require_carrier, service
from app.api.schemas import (CarrierAccountResponse, CarrierClaimResponse, ClaimResponse, FullLoad,
                             OnboardingResponse, errors)
from app.security.principal import AuthUser
from app.web.rendering import redirect, render, wants_html

router = APIRouter(tags=["claims"])


@router.post("/loads/{load_id}/claims", status_code=201,
             responses={201: {"model": ClaimResponse}, 200: {"model": ClaimResponse, "description": "Same Idempotency-Key sent again: the first answer"},
                        **errors(401, 403, 404, 409, 422)})
def claim_load(request: Request, response: Response, load_id: UUID,
               idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
               form_key: Optional[str] = Form(default=None, alias="idempotencyKey", include_in_schema=False),
               user: AuthUser = Depends(require_carrier)):
    """Send the same Idempotency-Key again (a retry) and you get the same claim back
    with 200, instead of a second claim."""
    claim, replayed = service.claim_load(user, str(load_id), idempotency_key or form_key)
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=claimed")
    if replayed:
        response.status_code = 200
    return claim


@router.get("/loads/{load_id}/claim", responses={200: {"model": ClaimResponse}, **errors(401, 404)})
def get_claim(request: Request, load_id: UUID, user: AuthUser = Depends(authenticated)):
    claim = service.get_claim(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}")              # the load page shows the status
    return claim


@router.post("/loads/{load_id}/claims/pickup", responses={200: {"model": FullLoad}, **errors(401, 403, 404, 409, 422)})
def pick_up(request: Request, load_id: UUID,
            idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
            form_key: Optional[str] = Form(default=None, alias="idempotencyKey", include_in_schema=False),
            user: AuthUser = Depends(authenticated)):
    load, _ = service.pick_up(user, str(load_id), idempotency_key or form_key)
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=picked_up")
    return load


@router.post("/loads/{load_id}/claims/deliver", responses={200: {"model": FullLoad}, **errors(401, 403, 404, 409, 422)})
def deliver(request: Request, load_id: UUID,
            idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
            form_key: Optional[str] = Form(default=None, alias="idempotencyKey", include_in_schema=False),
            user: AuthUser = Depends(authenticated)):
    load, _ = service.deliver(user, str(load_id), idempotency_key or form_key)
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=delivered")
    return load


@router.post("/loads/{load_id}/cancel", responses={200: {"model": FullLoad}, **errors(401, 403, 404, 409)})
def cancel(request: Request, load_id: UUID, user: AuthUser = Depends(authenticated)):
    load = service.cancel(user, str(load_id))
    if wants_html(request):
        return redirect(f"/loads/{load_id}?notice=canceled")
    return load


@router.get("/carriers/{carrier_id}/claims", responses={200: {"model": list[CarrierClaimResponse]}, **errors(401, 403)})
def list_carrier_claims(request: Request, carrier_id: UUID, user: AuthUser = Depends(authenticated)):
    claims = service.list_carrier_claims(user, str(carrier_id))     # 403 unless it is you
    if wants_html(request):
        account = service.get_carrier_account(user, str(carrier_id))
        return render(request, "carrier_claims.html", {"title": "My claims", "claims": claims,
                                                       "account": account})
    return claims


@router.get("/carriers/{carrier_id}/onboarding", responses={200: {"model": OnboardingResponse}, **errors(401, 403)})
def start_onboarding(request: Request, carrier_id: UUID, user: AuthUser = Depends(authenticated)):
    """Send the carrier to Stripe to set up payouts. Stripe sends them back to .../onboarding/done,
    or back here for a new link if the old one expired."""
    here = f"{str(request.base_url).rstrip('/')}/carriers/{carrier_id}/onboarding"
    url = service.start_onboarding(user, str(carrier_id), return_url=f"{here}/done", refresh_url=here)
    if wants_html(request):
        return redirect(url)
    return {"onboardingUrl": url}


@router.get("/carriers/{carrier_id}/onboarding/done", responses={200: {"model": CarrierAccountResponse}, **errors(401, 403)})
def finish_onboarding(request: Request, carrier_id: UUID, user: AuthUser = Depends(authenticated)):
    account = service.finish_onboarding(user, str(carrier_id))
    if wants_html(request):
        notice = "onboarded" if account["onboarded"] else "onboarding_unfinished"
        return redirect(f"/carriers/{carrier_id}/claims?notice={notice}")
    return account
