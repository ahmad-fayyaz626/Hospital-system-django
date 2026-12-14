from django.core.management.base import BaseCommand

from clinic.mail import deliver_visit_email
from clinic.models import EmailLog


class Command(BaseCommand):
    help = "Deliver pending clinic emails. Delivery failures can be retried in Clinic operations."

    def handle(self, *args, **options):
        ids = list(EmailLog.objects.filter(status="pending").order_by("id").values_list("id", flat=True)[:100])
        for log_id in ids:
            deliver_visit_email(log_id)
        self.stdout.write(f"Processed {len(ids)} queued email(s).")
