"""Run with python browser_tests.py and Node playwright-core plus Chrome installed."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import os
import subprocess
import tempfile
from datetime import time, timedelta
from pathlib import Path

import django

os.environ["DJANGO_SETTINGS_MODULE"] = "carepulse.settings"
django.setup()

from django.conf import settings
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.db import connections
from django.test import Client, override_settings
from django.test.runner import DiscoverRunner
from django.utils import timezone

from clinic.models import Appointment, FollowUp, PaymentAttempt, WeeklySlot, User, EmailLog


@override_settings(DEBUG=True, EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   STRIPE_ENABLED=False, CLOUDINARY_ENABLED=False,
                   PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class BrowserFlow(StaticLiveServerTestCase):
    reset_sequences = True

    def race(self, *requests):
        ready = Barrier(len(requests))

        def post(request):
            account, url, data = request
            try:
                client = Client()
                client.force_login(User.objects.get(email=account + "@carepulse.example"))
                ready.wait(timeout=10)
                return client.post(url, data).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            return sorted(pool.map(post, requests))

    def test_concurrent_booking_and_transitions(self):
        call_command("seed_demo")
        tomorrow = timezone.localdate() + timedelta(days=1)
        data = {"doctor": 2, "appointment_date": tomorrow, "appointment_time": "10:30",
                "consultation_type": "clinic", "payment_method": "clinic"}
        codes = self.race(("patient", "/appointments/book/", data), ("patient2", "/appointments/book/", data))
        self.assertEqual(codes, [200, 302])
        self.assertEqual(Appointment.objects.filter(doctor_id=2, appointment_date=tomorrow).count(), 1)
        waiting = Appointment.objects.filter(checked_in_at__isnull=False).order_by("appointment_time").first()
        start = ("doctor", f"/doctor/visits/{waiting.pk}/start/", {})
        cancel = (waiting.patient.email.split("@")[0], f"/appointments/{waiting.pk}/cancel/", {})
        self.assertEqual(self.race(start, cancel), [302, 302])
        waiting.refresh_from_db()
        self.assertIn((waiting.status, bool(waiting.consultation_started_at)), [("cancelled", False), ("booked", True)])
        if waiting.status == "cancelled":
            waiting = Appointment.objects.get(checked_in_at__isnull=False, status="booked")
            self.race(("doctor", f"/doctor/visits/{waiting.pk}/start/", {}))
        complete = ("doctor", f"/doctor/visits/{waiting.pk}/complete/", {"notes": "Once"})
        self.assertEqual(self.race(complete, complete), [302, 302])
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "completed")
        self.assertEqual(EmailLog.objects.filter(appointment=waiting, event="review").count(), 1)

    def test_browser(self):
        call_command("seed_demo")
        visit = Appointment.objects.get(pk=1)
        today = timezone.localdate()
        WeeklySlot.objects.create(doctor_id=2, weekday=today.weekday(), slot_time=time(23, 59))
        FollowUp.objects.create(question_id=1, message="Thank you")
        Appointment.objects.create(patient=visit.patient, doctor=visit.doctor, appointment_date=visit.appointment_date,
                                   appointment_time=time(12), booked_fee=2200, status="cancelled", cancellation_reason="leave")
        PaymentAttempt.objects.create(patient=visit.patient, doctor_id=2, visit_date=visit.appointment_date,
                                      visit_time=time(12), visit_type="clinic", amount_minor=300000,
                                      reference="browser-test", expires_at=timezone.now()+timedelta(minutes=35))
        subprocess.run(["node", str(Path(__file__).with_suffix(".cjs")), self.live_server_url], check=True, timeout=240)
        finished = Appointment.objects.get(doctor_id=2, appointment_date=today)
        self.assertEqual(finished.status, "completed")
        self.assertEqual(finished.payment_state, "clinic_paid")
        self.assertIsNotNone(finished.consultation_finished_at)
        self.assertEqual(finished.doctor_notes, "Browser follow-up")
        self.assertEqual(finished.emaillog_set.filter(event="review", status="sent").count(), 1)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        settings.DATABASES["default"]["TEST"]["NAME"] = str(Path(folder) / "test.sqlite3")
        raise SystemExit(bool(DiscoverRunner().run_tests(["__main__.BrowserFlow"])))
