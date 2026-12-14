from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from clinic.models import PaymentAttempt
from clinic.payments import refresh_checkout


class Command(BaseCommand):
    help = "Refresh open Stripe sessions and retry pending refunds after provider or webhook outages."

    def handle(self, *args, **options):
        if not settings.STRIPE_ENABLED:
            raise CommandError("Enable and configure Stripe before reconciling payments.")
        attempts = PaymentAttempt.objects.filter(
            state__in=["open", "refund_pending"], session_id__isnull=False,
        ).order_by("pk")
        failures = 0
        for attempt in attempts.iterator():
            try:
                refresh_checkout(attempt)
            except Exception:
                failures += 1
                self.stderr.write(f"Stripe could not reconcile local payment {attempt.pk}.")
        if failures:
            raise CommandError(f"Failed to reconcile {failures} payment(s).")
        self.stdout.write("Payment reconciliation finished.")
