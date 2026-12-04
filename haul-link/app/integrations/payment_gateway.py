"""Payment gateway

Two kinds of calls:
- Account setup (sign up, carrier payout setup) is called by the service while the user waits.
- Moving money (charge, transfer, refund) is called only by the outbox worker
  (app/services/outbox_worker.py). Every money call gets an idempotency key, so a retry
  never charges or pays twice.
"""
from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from decimal import Decimal

import stripe

from app.config import settings
from app.domains.errors import PaymentFailed
from app.domains.money import Money

logging.getLogger("stripe").setLevel(logging.WARNING)      # Stripe logs every request otherwise

class PaymentGateway(ABC):
    # ---- accounts (called by the service) ----
    @abstractmethod
    def create_shipper_customer(self, *, name: str, email: str) -> tuple[str, str]:
        """Create the shipper's customer and save a card for later charges.
        Returns (customer id, payment method id)."""

    @abstractmethod
    def create_carrier_account(self, *, name: str, email: str) -> str:
        """Create the carrier's connected account that receives the payouts. Returns its id."""

    @abstractmethod
    def onboarding_link(self, *, account_id: str, return_url: str, refresh_url: str) -> str:
        """The page where the carrier fills in their payout details."""

    @abstractmethod
    def is_onboarded(self, account_id: str) -> bool:
        """True once the carrier's account can receive transfers."""

    @abstractmethod
    def carrier_balance(self, account_id: str) -> Money:
        """Money waiting in the carrier's account (available + pending)."""

    # ---- money (called by the outbox worker) ----
    @abstractmethod
    def hold_funds(self, *, customer_id: str, payment_method_id: str, amount: Money,
                   transfer_group: str, idempotency_key: str) -> str:
        """Charge the shipper's saved card. The money stays in HaulLink's account until the
        load is delivered or canceled. Returns the gateway's reference for this charge.
        Raises PaymentFailed if the card is declined."""

    @abstractmethod
    def capture_funds(self, *, reference: str, account_id: str, payout: Money,
                      transfer_group: str, idempotency_key: str) -> str:
        """Send the carrier's payout from HaulLink's account to the carrier's account.
        HaulLink keeps the rest (its fee). Returns the gateway's reference for the transfer."""

    @abstractmethod
    def release_hold(self, *, reference: str, idempotency_key: str) -> str:
        """Give the money back to the shipper's card. Returns the reference for the refund."""


class StubPaymentGateway(PaymentGateway):
    """Fake payment gateway, used when no STRIPE_SECRET_KEY is set (for example by the tests)."""

    CARD_LIMIT = Decimal("50000.00")

    def __init__(self):
        self.references: dict[str, str] = {}      # idempotency key -> reference

    def create_shipper_customer(self, *, name, email):
        return f"cus_stub_{uuid.uuid4().hex[:12]}", f"pm_stub_{uuid.uuid4().hex[:12]}"

    def create_carrier_account(self, *, name, email):
        return f"acct_stub_{uuid.uuid4().hex[:12]}"

    def onboarding_link(self, *, account_id, return_url, refresh_url):
        return return_url                          # nothing to fill in

    def is_onboarded(self, account_id):
        return True

    def carrier_balance(self, account_id):
        return Money(Decimal("0.00"), "CAD")       # the fake gateway keeps no balances

    def hold_funds(self, *, customer_id, payment_method_id, amount, transfer_group, idempotency_key):
        if idempotency_key in self.references:
            return self.references[idempotency_key]
        if amount.amount > self.CARD_LIMIT:
            raise PaymentFailed("The shipper's card was declined.")
        reference = f"stub_{uuid.uuid4().hex[:12]}"
        self.references[idempotency_key] = reference
        return reference

    def capture_funds(self, *, reference, account_id, payout, transfer_group, idempotency_key):
        return f"stub_transfer_{reference}"

    def release_hold(self, *, reference, idempotency_key):
        return f"stub_refund_{reference}"


CARRIER_PRODUCT_DESCRIPTION = (
    "Owner-operator trucking. I haul freight for shippers who book my loads on HaulLink. "
    "The shippers pay through HaulLink, and I am paid after each delivery."
)


def to_cents(money: Money) -> int:
    """Stripe counts money in cents: $600.00 -> 60000."""
    return int((money.amount * 100).quantize(Decimal("1")))


class StripePaymentGateway(PaymentGateway):
    """Talks to Stripe (use a sandbox / test mode key).

    Flow ("separate charges and transfers"):
    claim    -> PaymentIntent: charge the shipper's saved card into HaulLink's account
    deliver  -> Transfer: send the payout to the carrier's connected account
    cancel   -> Refund: give the money back to the shipper
    """

    # Stripe's test Visa card. A real sign up page would show Stripe's card form instead.
    TEST_CARD = "pm_card_visa"
    #TEST_CARD = "pm_card_chargeCustomerFail"        # for testing a declined card

    # Card payments only, confirmed by the server, so Stripe never needs to redirect anyone
    NO_REDIRECTS = {"enabled": True, "allow_redirects": "never"}

    def __init__(self, secret_key: str):
        self.client = stripe.StripeClient(secret_key)

    # ---- accounts ----
    def create_shipper_customer(self, *, name, email):
        customer = self.client.v1.customers.create({"name": name, "email": email})

        # TODO In future, implement a real card setup for the shipper in the front end. 
        # For now, we use a test card to simulate the process.
        setup_intent = self.client.v1.setup_intents.create({
            "customer": customer.id, "payment_method": self.TEST_CARD, "usage": "off_session",
            "confirm": True, "automatic_payment_methods": self.NO_REDIRECTS})
        return customer.id, setup_intent.payment_method

    def create_carrier_account(self, *, name, email):
        
        account = self.client.v2.core.accounts.create({
            "contact_email": email, "display_name": name,
            "dashboard": "express", "identity": {"country": "ca"},
            "defaults": {
                "responsibilities": {"fees_collector": "application", "losses_collector": "application"},
                "profile": {"product_description": CARRIER_PRODUCT_DESCRIPTION},
            },
            "configuration": {"recipient": {"capabilities": {
                "stripe_balance": {"stripe_transfers": {"requested": True}}}}},
        })
        return account.id

    def onboarding_link(self, *, account_id, return_url, refresh_url):
        link = self.client.v2.core.account_links.create({
            "account": account_id,
            "use_case": {"type": "account_onboarding", "account_onboarding": {
                "return_url": return_url, "refresh_url": refresh_url}},
        })
        return link.url

    def is_onboarded(self, account_id):
        account = self.client.v2.core.accounts.retrieve(account_id, {"include": ["configuration.recipient"]})
        transfers = account.configuration.recipient.capabilities.stripe_balance.stripe_transfers
        return transfers.status == "active"

    def carrier_balance(self, account_id):
        balance = self.client.v1.balance.retrieve(options={"stripe_account": account_id})
        cents = sum(entry.amount for entry in balance.available + balance.pending if entry.currency == "cad")
        return Money(Decimal(cents) / 100, "CAD")

    # ---- money ----
    def hold_funds(self, *, customer_id, payment_method_id, amount, transfer_group, idempotency_key):
        try:
            payment_intent = self.client.v1.payment_intents.create({
                "amount": to_cents(amount), "currency": amount.currency.lower(),
                "customer": customer_id, "payment_method": payment_method_id,
                "off_session": True, "confirm": True,          # the shipper is not there to click
                "automatic_payment_methods": self.NO_REDIRECTS,
                "transfer_group": transfer_group,
            }, {"idempotency_key": idempotency_key})
        except stripe.CardError as declined:                   # also covers "authentication_required"
            raise PaymentFailed(declined.user_message or "The shipper's card was declined.")
        return payment_intent.id

    def capture_funds(self, *, reference, account_id, payout, transfer_group, idempotency_key):
        payment_intent = self.client.v1.payment_intents.retrieve(reference)
        transfer = self.client.v1.transfers.create({
            "amount": to_cents(payout), "currency": payout.currency.lower(),
            "destination": account_id, "transfer_group": transfer_group,
            # pay out of this charge, even if Stripe has not made its money "available" yet
            "source_transaction": payment_intent.latest_charge,
        }, {"idempotency_key": idempotency_key})
        return transfer.id

    def release_hold(self, *, reference, idempotency_key):
        refund = self.client.v1.refunds.create({"payment_intent": reference},
                                               {"idempotency_key": idempotency_key})
        return refund.id


def make_payment_gateway() -> PaymentGateway:
    """Stripe when a STRIPE_SECRET_KEY is set, otherwise the fake gateway."""
    if settings.stripe_secret_key:
        return StripePaymentGateway(settings.stripe_secret_key)
    return StubPaymentGateway()
