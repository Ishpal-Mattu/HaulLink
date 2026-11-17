from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import Services, get_principal, get_services, require_carrier
from app.api.schemas import claim_out, load_out
from app.security.principal import Principal
from app.services.claim_service import ClaimView
from app.services.load_service import LoadView

router = APIRouter(tags=["claims"])


@router.post("/loads/{load_id}/claims", status_code=201)
def claim_load(load_id: UUID, response: Response,
               idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
               carrier: Principal = Depends(require_carrier), s: Services = Depends(get_services)):
    result = s.claims.claim_load(carrier, str(load_id), idempotency_key)
    if result.replayed:
        response.status_code = 200
    return claim_out(ClaimView(result.claim, include_revenue=True))


@router.get("/loads/{load_id}/claim")
def get_claim(load_id: UUID, actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return claim_out(s.claims.get_claim_for_load(actor, str(load_id)))


@router.post("/loads/{load_id}/claims/pickup")
def pickup(load_id: UUID, actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return load_out(LoadView(s.claims.mark_picked_up(actor, str(load_id)), full=True))


@router.post("/loads/{load_id}/claims/deliver")
def deliver(load_id: UUID, actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return load_out(LoadView(s.claims.mark_delivered(actor, str(load_id)), full=True))


@router.post("/loads/{load_id}/cancel")
def cancel(load_id: UUID, actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return load_out(LoadView(s.claims.cancel(actor, str(load_id)), full=True))


@router.get("/carriers/{carrier_id}/claims")
def list_carrier_claims(carrier_id: UUID, actor: Principal = Depends(get_principal),
                        s: Services = Depends(get_services)):
    return [claim_out(v) for v in s.claims.list_claims_for_carrier(actor, str(carrier_id))]
