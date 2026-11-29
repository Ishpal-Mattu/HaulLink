from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from app.domains.enums import EquipmentType, LedgerEntryType, LoadStatus, OutboxEvent, Role
from app.domains.money import Money
from app.domains.models import Load, Shipper, Carrier, Payment, Claim, OutboxEntry


@dataclass(frozen=True)
class Credentials:
    """What the login flow needs. Kept out of the domain entities on purpose."""
    user_id: str
    role: Role
    password_hash: str = field(repr=False)


class ClaimRepository(ABC):
    @abstractmethod
    def get_claim(self, claim_id: str, for_update: bool = False) -> Optional[Claim]: ...

    @abstractmethod
    def save_claim(self, claim: Claim): ...

    @abstractmethod
    def update_claim(self, claim_id: str, claim: Claim): ...

    @abstractmethod
    def delete_claim(self, claim_id: str): ...

    @abstractmethod
    def get_active_claim_for_load(self, load_id: str) -> Optional[Claim]:
        """The live claim for this load (status CLAIMED or COMPLETED), if any.
        At most one exists, enforced by the uq_claims_one_active_per_load index."""

    @abstractmethod
    def list_claims_by_carrier(self, carrier_id: str) -> list[Claim]: ...


class LoadRepository(ABC):
    @abstractmethod
    def get_load(self, load_id: str, for_update: bool = False) -> Optional[Load]: ...

    @abstractmethod
    def save_load(self, load: Load): ...

    @abstractmethod
    def update_load(self, load_id: str, load: Load): ...

    @abstractmethod
    def delete_load(self, load_id: str): ...

    @abstractmethod
    def hold_if_open(self, load_id: str, carrier_id: str) -> bool:
        """Race guard #1: UPDATE ... SET status='on_hold', claimed_by=:carrier
        WHERE id=:id AND status='open'. True only for the single winner."""

    @abstractmethod
    def transition_load_status(self, load_id: str, expected: LoadStatus, new: LoadStatus,
                               only_if_carrier: Optional[str] = None,
                               clear_carrier: bool = False) -> bool:
        """Compare-and-set: UPDATE ... SET status=:new WHERE id=:id AND status=:expected
        [AND claimed_by=:only_if_carrier]. True if exactly one row changed."""

    @abstractmethod
    def release_stale_holds(self, cutoff: datetime) -> int:
        """Reopen loads stuck in on_hold since before `cutoff` (crash recovery).
        Kept for a later stage of the project; nothing calls it yet."""

    @abstractmethod
    def list_open_loads(self, equipment: Optional[EquipmentType] = None,
                        limit: int = 50, offset: int = 0) -> list[Load]: ...

    @abstractmethod
    def list_loads_by_shipper(self, shipper_id: str) -> list[Load]: ...


class CarrierRepository(ABC):
    @abstractmethod
    def get_carrier(self, carrier_id: str, for_update: bool = False) -> Optional[Carrier]: ...

    @abstractmethod
    def save_carrier(self, carrier: Carrier, password_hash: str): ...

    @abstractmethod
    def update_carrier(self, carrier_id: str, carrier: Carrier): ...

    @abstractmethod
    def delete_carrier(self, carrier_id: str): ...

    @abstractmethod
    def credit_carrier_balance(self, carrier_id: str, amount: Money) -> None:
        """Atomic `balance = balance + amount` (no read-modify-write)."""


class ShipperRepository(ABC):
    @abstractmethod
    def get_shipper(self, shipper_id: str, for_update: bool = False) -> Optional[Shipper]: ...

    @abstractmethod
    def save_shipper(self, shipper: Shipper, password_hash: str): ...

    @abstractmethod
    def update_shipper(self, shipper_id: str, shipper: Shipper): ...

    @abstractmethod
    def delete_shipper(self, shipper_id: str): ...


class CredentialsRepository(ABC):
    @abstractmethod
    def get_credentials_by_email(self, email: str) -> Optional[Credentials]: ...


class IdempotencyKeyRepository(ABC):
    @abstractmethod
    def get_idempotency_key(self, key: str, carrier_id: str,
                            with_for_update: bool = False) -> Optional[tuple[str, dict]]:
        """Returns (request_hash, {"status": int, "body": dict}) or None."""

    @abstractmethod
    def save_idempotency_key(self, key: str, carrier_id: str, request_hash: str,
                             status: int, body: dict) -> bool:
        """Insert-if-absent. Returns False if the (key, carrier) already existed."""


class PaymentRepository(ABC):
    @abstractmethod
    def get_payment(self, payment_id: str, for_update: bool = False) -> Optional[Payment]: ...

    @abstractmethod
    def get_payment_by_claim(self, claim_id: str) -> Optional[Payment]: ...

    @abstractmethod
    def save_payment(self, payment: Payment): ...

    @abstractmethod
    def update_payment(self, payment_id: str, payment: Payment): ...

    @abstractmethod
    def delete_payment(self, payment_id: str): ...

    @abstractmethod
    def add_ledger_entry(self, payment: Payment, entry_type: LedgerEntryType, amount: Money): ...

    @abstractmethod
    def credit_bank_balance(self, amount: Money) -> None: ...


class OutboxRepository(ABC):
    @abstractmethod
    def add_outbox_entry(self, event_type: OutboxEvent, payment_id: str, payload: dict): ...

    @abstractmethod
    def take_due_outbox_entries(self, limit: int = 10, lease_seconds: int = 60) -> list[OutboxEntry]: ...

    @abstractmethod
    def mark_outbox_done(self, entry_id: int): ...

    @abstractmethod
    def record_outbox_failure(self, entry_id: int, error: str, retry_at: Optional[datetime]): ...


class HaulLinkRepository(ClaimRepository, LoadRepository, CarrierRepository, ShipperRepository,
                         CredentialsRepository, IdempotencyKeyRepository, PaymentRepository,
                         OutboxRepository, ABC):
    """Everything the service needs from storage. The service only knows this list of
    methods, not that the data lives in PostgreSQL."""
