"""Domain errors. The API layer maps each `code` to an HTTP status."""


class DomainError(Exception):
    code = "DOMAIN_ERROR"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.code)
        self.message = message or self.code


class ValidationError(DomainError):
    code = "VALIDATION_ERROR"          # -> 422


class LoadNotFound(DomainError):
    code = "LOAD_NOT_FOUND"            # -> 404


class ClaimNotFound(DomainError):
    code = "CLAIM_NOT_FOUND"           # -> 404


class LoadAlreadyClaimed(DomainError):
    code = "LOAD_ALREADY_CLAIMED"      # -> 409

    def __init__(self, load_id: str):
        super().__init__(f"Load {load_id} is no longer available.")
        self.load_id = load_id


class InvalidStateTransition(DomainError):
    code = "INVALID_STATE_TRANSITION"  # -> 409


class NotOwner(DomainError):
    code = "FORBIDDEN"                 # -> 403 (generic on purpose)

    def __init__(self):
        super().__init__("You are not allowed to perform this action.")


class IdempotencyConflict(DomainError):
    code = "IDEMPOTENCY_KEY_REUSED"    # -> 422, same key with a different request


class PaymentFailed(DomainError):
    code = "PAYMENT_FAILED"            # -> 502/402, triggers compensation


class InvalidCredentials(DomainError):
    code = "INVALID_CREDENTIALS"       # -> 401 (same message for bad email or bad password)

    def __init__(self):
        super().__init__("Invalid email or password.")
