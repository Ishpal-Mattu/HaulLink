"""Browser-only pages: the home page, the forms, and where the forms are sent.

An HTML form sends "form data", not JSON. So each form posts to its own /web/... route,
which reads the form fields, calls the SAME service the JSON API uses, and then sends the
browser to the next page (a redirect).
"""
from datetime import datetime
from typing import Annotated, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Form, Request
from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from app.api.deps import require_shipper, service
from app.api.schemas import NewLoadRequest, RegisterRequest
from app.domains.enums import Role
from app.domains.errors import EmailAlreadyRegistered, InvalidCredentials, ValidationError
from app.security.principal import AuthUser
from app.web.rendering import (TIME_ZONES, redirect, render, set_login_cookie,
                               validation_messages, wants_html)

router = APIRouter(include_in_schema=False)      # hidden from /docs: these are not API routes


# ---------------------------------------------------------------- home page
@router.get("/")
def index(request: Request):
    if wants_html(request):
        return render(request, "index.html", {"title": "HaulLink"})
    return {"name": "HaulLink", "docs": "/docs", "health": "/health"}


@router.get("/login")
def login_shortcut():
    return redirect("/auth/login")


@router.get("/register")
def register_shortcut():
    return redirect("/auth/register")


# -------------------------------------------------------------------- login
@router.get("/auth/login")
def login_page(request: Request):
    return render(request, "login.html", {"title": "Log in", "form": {}})


@router.post("/web/login")
def login_form(request: Request, email: Annotated[str, Form()] = "",
               password: Annotated[str, Form()] = ""):
    try:
        token = service.login(email, password)
    except InvalidCredentials:
        return render(request, "login.html", {"title": "Log in", "error": "Invalid email or password.",
                                              "form": {"email": email}}, status_code=401)
    return set_login_cookie(redirect("/loads?notice=logged_in"), token)


# ----------------------------------------------------------------- register
@router.get("/auth/register")
def register_choice(request: Request):
    return render(request, "register.html", {"title": "Create an account", "role": None, "form": {}})


@router.get("/auth/register/{role}")
def register_page(request: Request, role: Role):
    return render(request, "register.html", {"title": f"Create a {role.value} account",
                                             "role": role.value, "form": {}})


@router.post("/web/register/{role}")
def register_form(request: Request, role: Role, name: Annotated[str, Form()] = "",
                  email: Annotated[str, Form()] = "", password: Annotated[str, Form()] = ""):
    def page_with_errors(errors: list[str], status: int):
        return render(request, "register.html", {
            "title": f"Create a {role.value} account", "role": role.value,
            "form": {"name": name, "email": email}, "errors": errors}, status_code=status)

    try:
        body = RegisterRequest(name=name, email=email, password=password)   # same rules as the API
        account = service.register(role, body.name, body.email, body.password)
    except PydanticValidationError as exc:
        return page_with_errors(validation_messages(exc), 422)
    except EmailAlreadyRegistered:
        return page_with_errors(["This email is already registered."], 409)
    except ValidationError as exc:
        return page_with_errors([exc.message], 422)

    token = service.login(body.email, body.password)          # log the new user straight in
    if role == Role.CARRIER:
        return set_login_cookie(redirect(f"/carriers/{account['id']}/onboarding"), token)   # payout setup
    return set_login_cookie(redirect("/loads?notice=registered"), token)


# --------------------------------------------------------------- post a load
class LoadForm(BaseModel):
    """The fields of the "Post a load" form. Names match the name="..." in load_new.html.
    Everything arrives as text; NewLoadRequest checks it properly afterwards."""
    title: str = ""
    description: str = ""
    weightKg: str = ""
    equipmentType: str = ""
    palletCount: str = ""
    instructions: str = ""
    totalPrice: str = ""
    currency: str = ""
    detailsConfirmed: str = ""
    pickupAddress: str = ""
    pickupCity: str = ""
    pickupRegion: str = ""
    pickupPostalCode: str = ""
    pickupCountry: str = ""
    pickupContactName: str = ""
    pickupContactPhone: str = ""
    pickupWindowStart: str = ""
    pickupWindowEnd: str = ""
    pickupTimeZone: str = ""
    deliveryAddress: str = ""
    deliveryCity: str = ""
    deliveryRegion: str = ""
    deliveryPostalCode: str = ""
    deliveryCountry: str = ""
    deliveryContactName: str = ""
    deliveryContactPhone: str = ""
    deliveryWindowStart: str = ""
    deliveryWindowEnd: str = ""
    deliveryTimeZone: str = ""
    idempotencyKey: str = ""


def _to_api_shape(f: LoadForm) -> dict:
    """Turn the flat form fields into the same shape the JSON API accepts."""
    def with_time_zone(value: str, tz_name: str) -> Optional[datetime]:
        """<input type="datetime-local"> sends '2026-11-20T08:00' with no time zone.
        Attach the zone the shipper picked."""
        if not value:
            return None
        try:
            return datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(tz_name))
        except (ValueError, ZoneInfoNotFoundError):
            return None

    def location(prefix: str) -> dict:
        get = lambda name: getattr(f, prefix + name)
        return {"address": get("Address"), "city": get("City"), "region": get("Region"),
                "postalCode": get("PostalCode"), "country": get("Country"),
                "contactName": get("ContactName"), "contactPhone": get("ContactPhone")}

    return {
        "title": f.title, "description": f.description,
        "weightKg": f.weightKg or None, "equipmentType": f.equipmentType or None,
        "palletCount": f.palletCount or None, "instructions": f.instructions or None,
        "pickup": location("pickup"), "delivery": location("delivery"),
        "pickupWindowStart": with_time_zone(f.pickupWindowStart, f.pickupTimeZone),
        "pickupWindowEnd": with_time_zone(f.pickupWindowEnd, f.pickupTimeZone),
        "deliveryWindowStart": with_time_zone(f.deliveryWindowStart, f.deliveryTimeZone),
        "deliveryWindowEnd": with_time_zone(f.deliveryWindowEnd, f.deliveryTimeZone),
        "totalPrice": f.totalPrice or None, "currency": f.currency or None,
    }


@router.get("/loads/new")
def new_load_page(request: Request, user: AuthUser = Depends(require_shipper)):
    return render(request, "load_new.html", {"title": "Post a load", "form": {}})


@router.post("/web/loads")
def new_load_form(request: Request, form: Annotated[LoadForm, Form()],
                  user: AuthUser = Depends(require_shipper)):
    errors: list[str] = []
    if form.detailsConfirmed != "true":
        errors.append("Please confirm that the shipment details are accurate.")
    if form.pickupTimeZone not in TIME_ZONES or form.deliveryTimeZone not in TIME_ZONES:
        errors.append("Choose a time zone for pickup and delivery.")
    if not errors:
        try:
            body = NewLoadRequest.model_validate(_to_api_shape(form))     # same rules as the API
            load, _ = service.create_load(user, body.model_dump(), form.idempotencyKey)
            return redirect(f"/loads/{load['id']}?notice=created")
        except PydanticValidationError as exc:
            errors = validation_messages(exc)
        except ValidationError as exc:                    # domain rules, e.g. time windows
            errors = [exc.message]
    return render(request, "load_new.html", {"title": "Post a load", "errors": errors,
                                             "form": form.model_dump()}, status_code=422)
