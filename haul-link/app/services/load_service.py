from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from app.domains.enums import EquipmentType, Role
from app.domains.errors import LoadNotFound, NotOwner, Unauthenticated
from app.domains.models import Contact, Load, Location, TimeWindow
from app.domains.money import Money
from app.repositories.haul_link_repo import HaulLinkRepository
from app.security.principal import Principal


@dataclass(frozen=True)
class NewLocation:
    address: str
    city: str
    region: str
    postal_code: str
    country: str
    contact_name: str
    contact_phone: str


@dataclass(frozen=True)
class NewLoad:
    """Everything the shipper may choose. Deliberately has NO shipper_id, status or fee."""
    title: str
    description: str
    weight_kg: float
    equipment_needed: EquipmentType
    pickup: NewLocation
    delivery: NewLocation
    pickup_window_start: datetime
    pickup_window_end: datetime
    delivery_window_start: datetime
    delivery_window_end: datetime
    price: Decimal
    currency: str
    pallet_count: Optional[int] = None
    instructions: Optional[str] = None


@dataclass(frozen=True)
class LoadView:
    load: Load
    full: bool          # False -> public listing: city-level locations, no contacts/street address


def _location(n: NewLocation) -> Location:
    return Location(address=n.address, city=n.city, region=n.region, postal_code=n.postal_code,
                    country=n.country, contact=Contact(name=n.contact_name, phone=n.contact_phone))


def is_load_participant(actor: Principal, load: Load) -> bool:
    """The shipper who owns the load, or the carrier who holds/claimed it. Role AND id must match."""
    if actor.role == Role.SHIPPER:
        return load.shipper_id == actor.user_id
    if actor.role == Role.CARRIER:
        return load.claimed_by_carrier_id == actor.user_id
    return False


class LoadService:
    def __init__(self, repo: HaulLinkRepository):
        self._repo = repo

    def create_load(self, actor: Principal, data: NewLoad) -> Load:
        actor.require_role(Role.SHIPPER)
        if self._repo.get_shipper(actor.user_id) is None:
            raise Unauthenticated("Unknown account.")
        load = Load(
            id=str(uuid.uuid4()),
            shipper_id=actor.user_id,                      # from the token, never from the payload
            title=data.title, description=data.description, weight_kg=data.weight_kg,
            equipment_needed=data.equipment_needed,
            pickup=_location(data.pickup), delivery=_location(data.delivery),
            pickup_window=TimeWindow(data.pickup_window_start, data.pickup_window_end),
            delivery_window=TimeWindow(data.delivery_window_start, data.delivery_window_end),
            price=Money(data.price, data.currency),
            pallet_count=data.pallet_count, instructions=data.instructions,
        )
        with self._repo.transaction():
            self._repo.save_load(load)
        return load

    def get_load(self, actor: Principal, load_id: str) -> LoadView:
        """Participants see everything. Anyone authenticated sees OPEN loads in public form.
        Everything else looks like it does not exist (404, not 403)."""
        load = self._repo.get_load(load_id)
        if load is None:
            raise LoadNotFound()
        if is_load_participant(actor, load):
            return LoadView(load, full=True)
        if load.is_open:
            return LoadView(load, full=False)
        raise LoadNotFound()

    def list_open_loads(self, actor: Principal, equipment: Optional[EquipmentType] = None,
                        limit: int = 50, offset: int = 0) -> list[LoadView]:
        limit = max(1, min(limit, 100))
        offset = max(0, offset)
        return [LoadView(l, full=False) for l in self._repo.list_open_loads(equipment, limit, offset)]

    def list_loads_for_shipper(self, actor: Principal, shipper_id: str) -> list[LoadView]:
        actor.require_role(Role.SHIPPER)
        if actor.user_id != shipper_id:
            raise NotOwner()
        return [LoadView(l, full=True) for l in self._repo.list_loads_by_shipper(actor.user_id)]
