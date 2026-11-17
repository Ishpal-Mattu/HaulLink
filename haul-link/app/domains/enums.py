"""Domain enumerations. No framework or database imports allowed here."""
from enum import Enum


class Role(str, Enum):
    SHIPPER = "shipper"
    CARRIER = "carrier"


class EquipmentType(str, Enum):
    DRY_VAN = "dry_van"
    REEFER = "reefer"
    FLATBED = "flatbed"
    STEP_DECK = "step_deck"
    BOX_TRUCK = "box_truck"


class LoadStatus(str, Enum):
    OPEN = "open"
    ON_HOLD = "on_hold"
    CLAIMED = "claimed"
    PICKED_UP = "picked_up"
    DELIVERED = "delivered"
    CANCELED = "canceled"          # canceled by shipper or claiming carrier


class ClaimStatus(str, Enum):
    CLAIMED = "claimed"            # active claim, awaiting delivery
    COMPLETED = "completed"        # delivered and paid out
    CANCELED = "canceled"          # canceled by the carrier (or never picked up)
    PAYMENT_FAILED = "payment_failed"  # could not hold funds (card declined, etc.)


class PaymentStatus(str, Enum):
    PENDING = "pending"
    AUTHORIZED = "authorized"      # funds held (Stripe requires_capture)
    CAPTURED = "captured"          # funds taken, payout owed
    REFUNDED = "refunded"
    FAILED = "failed"


class Currency(str, Enum):
    CAD = "CAD"
    USD = "USD"
