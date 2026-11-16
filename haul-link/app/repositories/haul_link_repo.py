from abc import ABC, abstractmethod
from app.domains.models import Load, Shipper, Carrier, Payment, Claim

class ClaimRepository(ABC):
    @abstractmethod
    def get_claim(self, claim_id: str):
        pass

    @abstractmethod
    def save_claim(self, claim: Claim):
        pass

    @abstractmethod
    def update_claim(self, claim_id: str, claim: Claim):
        pass

    @abstractmethod
    def delete_claim(self, claim_id: str):
        pass

class LoadRepository(ABC):
    @abstractmethod
    def get_load(self, load_id: str):
        pass

    @abstractmethod
    def save_load(self, load: Load):
        pass

    @abstractmethod
    def update_load(self, load_id: str, load: Load):
        pass

    @abstractmethod
    def delete_load(self, load_id: str):
        pass

class CarrierRepository(ABC):
    @abstractmethod
    def get_carrier(self, carrier_id: str):
        pass

    @abstractmethod
    def save_carrier(self, carrier: Carrier):
        pass

    @abstractmethod
    def update_carrier(self, carrier_id: str, carrier: Carrier):
        pass

    @abstractmethod
    def delete_carrier(self, carrier_id: str):
        pass

class ShipperRepository(ABC):
    @abstractmethod
    def get_shipper(self, shipper_id: str):
        pass

    @abstractmethod
    def save_shipper(self, shipper: Shipper):
        pass

    @abstractmethod
    def update_shipper(self, shipper_id: str, shipper: Shipper):
        pass

    @abstractmethod
    def delete_shipper(self, shipper_id: str):
        pass

class IdempotencyKeyRepository(ABC):
    @abstractmethod
    def get_idempotency_key(self, key: str):
        pass

    @abstractmethod
    def save_idempotency_key(self, key: str, request_hash, status, body):
        pass


# Will implement in Phase 2
class PaymentRepository(ABC):
    @abstractmethod
    def get_payment(self, payment_id: str):
        pass

    @abstractmethod
    def save_payment(self, payment: Payment):
        pass

    @abstractmethod
    def update_payment(self, payment_id: str, payment: Payment):
        pass

    @abstractmethod
    def delete_payment(self, payment_id: str):
        pass

class HaulLinkRepository(ClaimRepository, LoadRepository, CarrierRepository, ShipperRepository, IdempotencyKeyRepository, PaymentRepository, ABC):
    """Abstract base class for the Haul Link repository."""
    def _transaction(self):
        """Context manager for database transactions."""
        raise NotImplementedError("Subclasses must implement this method.")
    
    def _get_session(self):
        """Context manager for database sessions."""
        raise NotImplementedError("Subclasses must implement this method.")