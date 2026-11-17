from fastapi import APIRouter, Depends

from app.api.deps import Services, get_services
from app.api.schemas import LoginRequest, RegisterRequest
from app.domains.enums import Role

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register/shipper", status_code=201)
def register_shipper(body: RegisterRequest, s: Services = Depends(get_services)):
    return {"id": s.auth.register(Role.SHIPPER, body.name, body.email, body.password), "role": "shipper"}


@router.post("/register/carrier", status_code=201)
def register_carrier(body: RegisterRequest, s: Services = Depends(get_services)):
    return {"id": s.auth.register(Role.CARRIER, body.name, body.email, body.password), "role": "carrier"}


@router.post("/login")
def login(body: LoginRequest, s: Services = Depends(get_services)):
    return {"accessToken": s.auth.login(body.email, body.password), "tokenType": "bearer"}
