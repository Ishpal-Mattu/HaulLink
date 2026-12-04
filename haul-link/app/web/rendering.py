"""Shared helpers for the HTML pages: templates, the login cookie, and choosing HTML or JSON.

How the format is chosen (content negotiation)
- HTML when the Accept header contains text/html. Browsers send this for page loads and
  form submissions.
- JSON otherwise: curl, httpx, fetch() and Swagger UI send */* or application/json.
- ?format=json or ?format=html forces a format, which is handy for testing in a browser.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from pydantic import ValidationError as PydanticValidationError

from app.config import settings
from app.domains.enums import EquipmentType
from app.domains.errors import Unauthenticated
from app.security.auth import TOKEN_TTL_SECONDS, auth_user_from_token

AUTH_COOKIE = "haullink_token"

templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

EQUIPMENT_LABELS = {
    EquipmentType.DRY_VAN.value: "Dry Van",
    EquipmentType.REEFER.value: "Refrigerated Trailer",
    EquipmentType.FLATBED.value: "Flatbed",
    EquipmentType.STEP_DECK.value: "Step Deck",
    EquipmentType.BOX_TRUCK.value: "Box Truck",
}

STATUS_BADGES = {
    "open": "success", "on_hold": "warning", "claimed": "primary", "picked_up": "info",
    "delivered": "secondary", "canceled": "dark", "completed": "secondary",
    "payment_failed": "danger",
}

TIME_ZONES = ["America/Toronto", "America/Halifax", "America/Winnipeg", "America/Edmonton",
              "America/Vancouver", "America/New_York", "America/Chicago", "America/Denver",
              "America/Los_Angeles", "UTC"]

# Fixed success messages chosen by a short code (?notice=claimed). Free text from the URL
# is never shown on the page.
NOTICES = {
    "registered": "Your account was created. Welcome to HaulLink.",
    "logged_in": "You are logged in.",
    "logged_out": "You are logged out.",
    "created": "Your load was posted.",
    "claimed": "Load claimed. We are holding the shipper's funds now; refresh in a moment.",
    "picked_up": "Load marked as picked up.",
    "delivered": "Load marked as delivered.",
    "canceled": "Load canceled.",
    "onboarded": "Your payout account is ready. You can claim loads now.",
    "onboarding_unfinished": "Your payout account is not ready yet. Click \"Set up payouts\" to finish.",
}


def _fmt_dt(value) -> str:
    """'2026-11-20T08:00:00-05:00' (how the service sends dates) -> '2026-11-20, 08:00 AM'."""
    return datetime.fromisoformat(value).strftime("%Y-%m-%d, %I:%M %p")


def _local_time(value: str) -> Markup:
    """A time shown in the user's own time zone, like '2026-11-20, 08:00 AM (America/Toronto)'.
    The script in _footer.html rewrites it in the browser; without JavaScript it stays in UTC."""
    utc = datetime.fromisoformat(value).astimezone(timezone.utc)
    return Markup(f'<time class="local-time" datetime="{utc.isoformat()}">'
                  f'{utc.strftime("%Y-%m-%d, %I:%M %p")} (UTC)</time>')


def _fmt_money(value) -> str:
    """'1500.00' -> '1,500.00'."""
    return f"{Decimal(value):,.2f}"


templates.env.filters["dt"] = _fmt_dt
templates.env.filters["money"] = _fmt_money
templates.env.filters["local_time"] = _local_time
templates.env.globals.update(EQUIPMENT_LABELS=EQUIPMENT_LABELS, STATUS_BADGES=STATUS_BADGES,
                             TIME_ZONES=TIME_ZONES)


# ------------------------------------------------------------------ negotiation
def wants_html(request: Request) -> bool:
    forced = request.query_params.get("format")
    if forced in ("json", "html"):
        return forced == "html"
    if request.url.path in ("/docs", "/redoc", "/openapi.json", "/health"):
        return False
    return "text/html" in request.headers.get("accept", "")


# ---------------------------------------------------------------------- output
def current_user(request: Request):
    """Who is looking at the page (Bearer header or login cookie), or None.
    Used only to draw the navigation bar; the routes do the real checks."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else request.cookies.get(AUTH_COOKIE)
    if not token:
        return None
    try:
        return auth_user_from_token(token)
    except Unauthenticated:
        return None


def render(request: Request, name: str, context: Optional[dict] = None, status_code: int = 200):
    ctx = {"user": current_user(request),
           "notice": NOTICES.get(request.query_params.get("notice", ""))}
    ctx.update(context or {})
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)      # 303: the browser follows with GET


def set_login_cookie(response, token: str):
    """Put the JWT in a cookie. The browser then sends it back on every request to this site.
    httponly: JavaScript cannot read it.   samesite=lax: other sites cannot make the browser
    send it on a POST.   secure: only over https (turned on with COOKIE_SECURE=true)."""
    response.set_cookie(AUTH_COOKIE, token, max_age=TOKEN_TTL_SECONDS, httponly=True,
                        samesite="lax", secure=settings.cookie_secure, path="/")
    return response


def validation_messages(exc: PydanticValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()]
