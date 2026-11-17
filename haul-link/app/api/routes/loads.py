from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.api.deps import Services, get_principal, get_services, require_shipper
from app.api.schemas import NewLoadRequest, load_out
from app.domains.enums import EquipmentType
from app.security.principal import Principal
from app.services.load_service import LoadView

router = APIRouter(tags=["loads"])


@router.post("/loads", status_code=201)
def create_load(body: NewLoadRequest, shipper: Principal = Depends(require_shipper),
                s: Services = Depends(get_services)):
    load = s.loads.create_load(shipper, body.to_service())
    return load_out(LoadView(load, full=True))


@router.get("/loads")
def list_open_loads(equipment_type: Optional[EquipmentType] = Query(default=None, alias="equipmentType"),
                    limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0),
                    actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return [load_out(v) for v in s.loads.list_open_loads(actor, equipment_type, limit, offset)]


@router.get("/loads/{load_id}")
def get_load(load_id: UUID, actor: Principal = Depends(get_principal), s: Services = Depends(get_services)):
    return load_out(s.loads.get_load(actor, str(load_id)))


@router.get("/shippers/{shipper_id}/loads")
def list_shipper_loads(shipper_id: UUID, actor: Principal = Depends(get_principal),
                       s: Services = Depends(get_services)):
    return [load_out(v) for v in s.loads.list_loads_for_shipper(actor, str(shipper_id))]
