"""Domain errors. The API layer maps each `code` to an HTTP status (app/api/errors.py)."""

from __future__ import annotations

class DomainError(Exception):
    code = "DOMAIN_ERROR"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code


class ValidationError(DomainError):
    code = "VALIDATION_ERROR"          # -> 422


class Unauthenticated(DomainError):
    code = "UNAUTHENTICATED"           # -> 401

    def __init__(self, message: str | None = None):
        super().__init__(message or "Authentication required.")


class InvalidCredentials(DomainError):
    code = "INVALID_CREDENTIALS"       # -> 401 (same message for bad email or bad password)

    def __init__(self):
        super().__init__("Invalid email or password.")


class NotOwner(DomainError):
    code = "FORBIDDEN"                 # -> 403 (generic on purpose)

    def __init__(self):
        super().__init__("You are not allowed to perform this action.")


class LoadNotFound(DomainError):
    code = "LOAD_NOT_FOUND"            # -> 404 (also used when the caller may not know the load exists)

    def __init__(self):
        super().__init__("Load not found.")


class ClaimNotFound(DomainError):
    code = "CLAIM_NOT_FOUND"           # -> 404

    def __init__(self):
        super().__init__("Claim not found.")


class LoadAlreadyClaimed(DomainError):
    code = "LOAD_ALREADY_CLAIMED"      # -> 409

    def __init__(self, load_id: str):
        super().__init__("This load is no longer available.")
        self.load_id = load_id


class InvalidStateTransition(DomainError):
    code = "INVALID_STATE_TRANSITION"  # -> 409


class EmailAlreadyRegistered(DomainError):
    code = "EMAIL_ALREADY_REGISTERED"  # -> 409


class IdempotencyConflict(DomainError):
    code = "IDEMPOTENCY_KEY_REUSED"    # -> 422, same key used for a different request

    def __init__(self):
        super().__init__("This Idempotency-Key was already used for a different request.")


class PaymentFailed(DomainError):
    code = "PAYMENT_FAILED"            # -> 402, load is put back to open

    def __init__(self, message: str | None = None):
        super().__init__(message or "We could not hold the shipper's funds for this load. "
                                    "The load is open again; please try again.")


class OnboardingRequired(DomainError):
    code = "ONBOARDING_REQUIRED"       # -> 403, the carrier has not finished the payout setup

    def __init__(self):
        super().__init__("Finish setting up your payout account before claiming loads.")
