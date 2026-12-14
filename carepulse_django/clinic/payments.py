import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .booking import create_booking
from .models import Appointment, PaymentAttempt

logger = logging.getLogger(__name__)


def stripe_api():
    """Load the SDK only for requests that use the configured integration."""
    if not settings.STRIPE_ENABLED:
        raise ValidationError("Online payments are unavailable. Please contact the clinic.")
    try:
        import stripe
    except ImportError as exc:
        raise ValidationError("The Stripe package is unavailable.") from exc
    stripe.api_key = settings.STRIPE_SECRET_KEY
    if not stripe.default_http_client:
        stripe.default_http_client = stripe.RequestsClient(timeout=15)
    return stripe


def checkout_url(attempt):
    """Create a reusable hosted session for an open hold."""
    stripe = stripe_api()
    if attempt.state != "open" or attempt.expires_at < timezone.now():
        raise ValidationError("This checkout has expired. Choose another time.")
    if attempt.session_id:
        session = stripe.checkout.Session.retrieve(attempt.session_id)
    else:
        # Stripe requires 30 minutes of remaining time when creating a session.
        if (attempt.expires_at - timezone.now()).total_seconds() < 1800:
            raise ValidationError("This checkout can no longer be opened. Cancel it and choose another time.")
        link = settings.APP_URL + reverse("payment_status", args=[attempt.reference])
        metadata = {"carepulse_checkout": attempt.reference}
        session = stripe.checkout.Session.create(
            mode="payment", allowed_payment_method_types=["card"], metadata=metadata,
            payment_intent_data={"metadata": metadata},
            expires_at=int(attempt.expires_at.timestamp()), success_url=link + "?checkout=success",
            cancel_url=link + "?returned=1",
            line_items=[{"quantity": 1, "price_data": {"currency": "pkr", "unit_amount": attempt.amount_minor,
                         "product_data": {"name": "Clinic appointment"}}}],
            idempotency_key=f"carepulse-checkout-{attempt.reference}",
        )
        PaymentAttempt.objects.filter(pk=attempt.pk, session_id__isnull=True).update(session_id=session.id)
        attempt.refresh_from_db(fields=["state", "released_at"])
        if attempt.released_at and session.status == "open":
            session = stripe.checkout.Session.expire(session.id)
    if session.status != "open" or not session.url:
        reconcile_session(session.to_dict())
        raise ValidationError("Checkout has closed. Review the payment status below.")
    return session.url


def reconcile_session(session):
    """Verify matching amount and session, then book or record a refund obligation."""
    ref = (session.get("metadata") or {}).get("carepulse_checkout")
    with transaction.atomic():
        attempt = PaymentAttempt.objects.select_related("appointment", "patient", "doctor").filter(reference=ref).first()
        if not attempt:
            return
        if (attempt.session_id not in {None, session["id"]} or session.get("mode") != "payment"
                or session.get("currency") != "pkr" or session.get("amount_total") != attempt.amount_minor):
            raise ValidationError("Checkout does not match the clinic's payment record.")
        if session.get("status") == "expired":
            PaymentAttempt.objects.filter(pk=attempt.pk, state="open").update(state="expired")
            return
        intent = session.get("payment_intent")
        if session.get("payment_status") != "paid" or not intent or attempt.state in {"paid", "refunded"}:
            return

        attempt.session_id, attempt.intent_id = session["id"], intent
        attempt.save(update_fields=["session_id", "intent_id"])
        if attempt.state != "refund_pending" and not attempt.released_at:
            try:
                create_booking(patient=attempt.patient, doctor=attempt.doctor, day=attempt.visit_date,
                               start=attempt.visit_time, reason=attempt.reason, actor=attempt.patient,
                               visit_type=attempt.visit_type, attempt=attempt)
                return
            except ValidationError:
                # A paid checkout may arrive after a hold or schedule has changed.
                pass
        if attempt.state != "refund_pending":
            attempt.state = "refund_pending"
            attempt.save(update_fields=["state"])
    issue_refund(attempt.pk)


def record_refund(refund, attempt_id=None):
    """Apply a refund response or event inside the same transaction as the visit status."""
    with transaction.atomic():
        pending = PaymentAttempt.objects.filter(state="refund_pending")
        if attempt_id:
            attempt = pending.filter(pk=attempt_id).first()
        else:
            ref = (refund.get("metadata") or {}).get("carepulse_checkout")
            attempt = pending.filter(refund_id=refund["id"]).first()
            if not attempt and ref:
                attempt = pending.filter(reference=ref, intent_id=refund.get("payment_intent")).first()
        if not attempt or (attempt.refund_id and attempt.refund_id != refund["id"]):
            return
        # A partial or unrelated refund must never settle the full clinic balance.
        if (refund.get("amount") != attempt.amount_minor or refund.get("currency") != "pkr"
                or refund.get("payment_intent") != attempt.intent_id):
            return
        attempt.refund_id = refund["id"]
        if refund.get("status") == "succeeded":
            attempt.state = "refunded"
            attempt.refund_failed_at = None
            Appointment.objects.filter(pk=attempt.appointment_id).update(payment_state="refunded")
        elif refund.get("status") in {"failed", "canceled"}:
            attempt.refund_failed_at = timezone.now()
        attempt.save(update_fields=["state", "refund_id", "refund_failed_at"])


def issue_refund(attempt_id):
    """Retry safely after outages by reusing the same Stripe idempotency key."""
    attempt = PaymentAttempt.objects.filter(pk=attempt_id, state="refund_pending", intent_id__isnull=False).first()
    if not attempt:
        return
    stripe = stripe_api()
    refund = (stripe.Refund.retrieve(attempt.refund_id) if attempt.refund_id else stripe.Refund.create(
        payment_intent=attempt.intent_id, metadata={"carepulse_checkout": attempt.reference},
        idempotency_key=f"carepulse-refund-{attempt.reference}",
    ))
    record_refund(refund.to_dict(), attempt.pk)


def try_refund(attempt_id):
    """Leave the persisted refund pending when the provider is temporarily unavailable."""
    try:
        issue_refund(attempt_id)
    except Exception:
        logger.warning("CarePulse refund could not be reconciled for payment %s", attempt_id)


def refresh_checkout(attempt, cancel=False):
    """Retrieve authoritative payment state and optionally expire an open Checkout."""
    if attempt.state == "refund_pending":
        issue_refund(attempt.pk)
        return
    if attempt.state != "open":
        return
    if not attempt.session_id:
        if not cancel:
            return
        # Mark an explicit release so a payment arriving from a concurrent
        # or timed-out Checkout request is returned instead of booked.
        released = PaymentAttempt.objects.filter(pk=attempt.pk, state="open", session_id__isnull=True).update(
            state="expired", released_at=timezone.now(),
        )
        if released:
            return
        attempt.refresh_from_db()
        if not attempt.session_id or attempt.state != "open":
            return
    stripe = stripe_api()
    session = stripe.checkout.Session.retrieve(attempt.session_id, expand=["payment_intent"])
    if cancel and session.status == "open":
        session = stripe.checkout.Session.expire(attempt.session_id)
    data = session.to_dict()
    intent = data.get("payment_intent")
    if isinstance(intent, dict):
        # Stripe Checkout can keep the session open after a failed card. Read its
        # latest intent error even when local webhook forwarding is unavailable.
        if data["status"] == "open" and intent.get("last_payment_error"):
            PaymentAttempt.objects.filter(pk=attempt.pk, state="open", failed_at__isnull=True).update(
                failed_at=timezone.now(),
            )
        data["payment_intent"] = intent["id"]
    reconcile_session(data)
