"""Loads: post, browse, view.

GET routes answer with a page for browsers and JSON for everyone else.
POST /loads is JSON only; the browser form posts to /web/loads (app/web/pages.py).
"""
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response

from app.api.deps import authenticated, require_shipper, service
from app.api.schemas import NewLoadRequest
from app.security.principal import AuthUser
from app.web.rendering import render, wants_html

router = APIRouter(tags=["loads"])


@router.post("/loads", status_code=201)
def create_load(body: NewLoadRequest, response: Response,
                idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
                user: AuthUser = Depends(require_shipper)):
    """NewLoadRequest rejects unknown fields, so a client cannot send shipperId or status.
    Send the same Idempotency-Key again (a retry) and you get the same load back with 200."""
    load, replayed = service.create_load(user, body.model_dump(), idempotency_key)
    if replayed:
        response.status_code = 200
    return load


@router.get("/loads")
def list_open_loads(request: Request,
                    equipment_type: Optional[str] = Query(default=None, alias="equipmentType"),
                    limit: int = Query(default=50, ge=1, le=100),
                    offset: int = Query(default=0, ge=0),
                    user: AuthUser = Depends(authenticated)):
    loads = service.list_open_loads(user, equipment_type, limit, offset)
    if wants_html(request):
        return render(request, "loads.html", {"title": "Open loads", "loads": loads,
                                              "equipment": equipment_type or ""})
    return loads


@router.get("/loads/{load_id}")
def get_load(request: Request, load_id: UUID, user: AuthUser = Depends(authenticated)):
    load = service.get_load(user, str(load_id))
    if wants_html(request):
        return render(request, "load_detail.html", {"title": load["title"], "load": load})
    return load


@router.get("/shippers/{shipper_id}/loads")
def list_shipper_loads(request: Request, shipper_id: UUID, user: AuthUser = Depends(authenticated)):
    loads = service.list_shipper_loads(user, str(shipper_id))       # 403 unless it is you
    if wants_html(request):
        return render(request, "shipper_loads.html", {"title": "My loads", "loads": loads})
    return loads
