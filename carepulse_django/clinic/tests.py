import hashlib
import hmac
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .booking import create_booking, estimate_queue_wait
from .models import (Answer, Appointment, DateSchedule, Doctor, EmailLog, FollowUp, PaymentAttempt,
                     Question, QueueEvent, Review, Specialty, User, WeeklySlot)
from .payments import reconcile_session, record_refund


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class ClinicFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.password = "A-fictional-password-2026"
        cls.specialty = Specialty.objects.create(name="General Medicine")
        cls.other_specialty = Specialty.objects.create(name="Dermatology")
        cls.admin = User.objects.create_user("admin@example.test", cls.password, full_name="Clinic Admin", role="admin")
        cls.desk = User.objects.create_user("desk@example.test", cls.password, full_name="Front Desk", role="receptionist")
        cls.one = User.objects.create_user("one@example.test", cls.password, full_name="Patient One")
        cls.two = User.objects.create_user("two@example.test", cls.password, full_name="Patient Two")
        cls.doctor = cls.make_doctor("sara", cls.specialty)
        cls.other_doctor = cls.make_doctor("hamza", cls.other_specialty)
        cls.day = timezone.localdate() + timedelta(days=3)
        for doctor in (cls.doctor, cls.other_doctor):
            for start in (time(10), time(10, 45), time(11, 30)):
                WeeklySlot.objects.create(doctor=doctor, weekday=cls.day.weekday(), slot_time=start)

    @classmethod
    def make_doctor(cls, name, specialty):
        user = User.objects.create_user(f"{name}@example.test", cls.password, full_name=f"Dr. {name.title()}", role="doctor")
        return Doctor.objects.create(user=user, specialty=specialty, qualification="MBBS", fee=2200,
                                     offers_video=True, video_fee=1800)

    def visit(self, patient=None, doctor=None, day=None, start=time(10), **fields):
        return Appointment.objects.create(
            patient=patient or self.one, doctor=doctor or self.doctor,
            appointment_date=day or self.day, appointment_time=start, booked_fee=2200, **fields,
        )

    def booking_data(self, doctor=None, start="10:00", **extra):
        return {
            "doctor": (doctor or self.doctor).pk, "appointment_date": self.day.isoformat(),
            "appointment_time": start, "consultation_type": "clinic", "payment_method": "clinic",
            "reason": "Fictional booking", **extra,
        }

    def test_signup_login_and_role_routing(self):
        password = "T8!mP2@x"
        payload = {"full_name": "New Patient", "email": "NEW@example.test", "phone": "+92 000 1234567",
                   "password1": password, "password2": password, "role": "admin"}
        invalid = self.client.post(reverse("signup"), {**payload, "password1": password[:-1], "password2": password[:-1]})
        self.assertContains(invalid, "at least 8 characters")
        self.assertRedirects(self.client.post(reverse("signup"), payload), reverse("login"))
        account = User.objects.get(email="new@example.test")
        self.assertEqual(account.role, "patient")
        self.assertTrue(account.check_password(password))
        self.assertRedirects(self.client.post(reverse("login"), {"username": "NEW@example.test", "password": password}),
                             reverse("workspace"), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse("workspace")), reverse("patient_dashboard"))
        self.assertEqual(self.client.get(reverse("operations")).status_code, 403)
        self.assertEqual(self.client.post(reverse("check_in"), {"token": "CP-000001"}).status_code, 403)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        for account, route in [(self.admin, "operations"), (self.desk, "reception"), (self.doctor.user, "doctor_dashboard")]:
            self.client.force_login(account)
            self.assertRedirects(self.client.get(reverse("workspace")), reverse(route))
            self.assertEqual(self.client.get(reverse("book_appointment")).status_code, 403)

    def test_profile_password_change_and_duplicate_email(self):
        self.client.force_login(self.one)
        response = self.client.post(reverse("profile"), {"action": "account", "full_name": self.one.full_name,
                                                            "email": self.two.email, "phone": "123456789"})
        self.assertContains(response, "An account already uses this email.")
        new = "Q8!cW3@y"
        invalid = self.client.post(reverse("profile"), {
            "action": "password", "old_password": self.password, "new_password1": new[:-1], "new_password2": new[:-1],
        })
        self.assertContains(invalid, "at least 8 characters")
        response = self.client.post(reverse("profile"), {
            "action": "password", "old_password": self.password, "new_password1": new, "new_password2": new,
        })
        self.assertRedirects(response, reverse("profile"))
        self.one.refresh_from_db()
        self.assertTrue(self.one.check_password(new))
        self.assertEqual(self.client.get(reverse("profile")).status_code, 200)

    def test_booking_conflicts_and_confirmation_email(self):
        self.client.force_login(self.one)
        query = {"doctor": self.doctor.pk, "date": self.day.isoformat()}
        self.assertContains(self.client.get(reverse("book_appointment"), query), "10:00")
        self.assertEqual(len(self.client.get(reverse("slots"), query).json()["times"]), 3)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("book_appointment"), self.booking_data())
        visit = Appointment.objects.get(patient=self.one)
        self.assertRedirects(response, reverse("appointment_slip", args=[visit.pk]))
        self.assertEqual(visit.payment_state, "clinic_due")
        self.assertEqual(EmailLog.objects.get(appointment=visit).status, "sent")
        self.assertIn("Appointment confirmed", mail.outbox[0].subject)
        self.assertNotIn("Fictional booking", mail.outbox[0].body)
        html, content_type = mail.outbox[0].alternatives[0]
        self.assertEqual(content_type, "text/html")
        self.assertIn("Open appointment slip", html)
        self.assertIn(visit.token, html)
        self.assertIn(reverse("appointment_slip", args=[visit.pk]), html)
        self.assertNotIn("Fictional booking", html)
        same_patient = self.client.post(reverse("book_appointment"), self.booking_data(doctor=self.other_doctor))
        self.assertContains(same_patient, "That start is no longer available.")
        self.client.force_login(self.two)
        same_slot = self.client.post(reverse("book_appointment"), self.booking_data())
        self.assertContains(same_slot, "That start is no longer available.")
        self.assertEqual(self.client.get(reverse("appointment_slip", args=[visit.pk])).status_code, 404)
        self.assertEqual(Appointment.objects.count(), 1)

    def test_directory_portrait_and_booking_when_hours_are_published(self):
        source = "https://res.cloudinary.com/example/image/upload/v123/carepulse/doctors/test-photo.jpg"
        self.doctor.photo_url = source
        self.doctor.save(update_fields=["photo_url"])
        cropped = source.replace("/image/upload/", "/image/upload/c_fill,g_face,w_240,h_240,f_auto,q_auto/")
        self.assertEqual(self.doctor.portrait_url, cropped)
        unlisted = self.make_doctor("no-hours", self.specialty)
        unlisted.photo_url = "https://example.test/portrait.jpg"
        self.assertEqual(unlisted.portrait_url, unlisted.photo_url)

        directory = self.client.get(reverse("home"), {"date": self.day.isoformat()})
        self.assertContains(directory, cropped)
        self.assertContains(directory, f'?doctor={self.doctor.pk}&amp;date={self.day.isoformat()}&amp;time=10:00"')
        self.assertContains(directory, "No openings listed")
        self.assertNotContains(directory, f'{reverse("book_appointment")}?doctor={unlisted.pk}&amp;')
        self.assertContains(self.client.get(reverse("doctor_detail", args=[self.doctor.pk])), cropped)

    def test_doctor_profile_lists_each_published_question_once(self):
        published = Question.objects.create(
            specialty=self.specialty, title="A published thread", details="Fictional test question.",
            status="approved", age=30, gender="Other",
        )
        pending = Question.objects.create(
            specialty=self.specialty, title="A pending thread", details="Fictional test question.",
            age=30, gender="Other",
        )
        Answer.objects.create(question=published, doctor=self.doctor, answer="First reply")
        Answer.objects.create(question=published, doctor=self.doctor, answer="Follow-up reply")
        Answer.objects.create(question=published, doctor=self.other_doctor, answer="Another doctor's reply")
        Answer.objects.create(question=pending, doctor=self.doctor, answer="Pending thread reply")

        profile = self.client.get(reverse("doctor_detail", args=[self.doctor.pk]))
        self.assertContains(profile, reverse("question_thread", args=[published.pk]), count=1)
        self.assertContains(profile, "2 answers from this doctor")
        self.assertNotContains(profile, pending.title)
        thread = self.client.get(reverse("question_thread", args=[published.pk]))
        self.assertContains(thread, "First reply")
        self.assertContains(thread, "Follow-up reply")

    def test_invalid_booking_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.one)
        route = reverse("book_appointment")
        self.assertEqual(client.post(route, self.booking_data()).status_code, 403)
        self.client.force_login(self.one)
        invalid = self.client.post(route, self.booking_data(start="04:12"))
        self.assertContains(invalid, "That start is no longer available.")
        invalid = self.client.post(route, self.booking_data(consultation_type="video"))
        self.assertContains(invalid, "Video visits require online payment.")
        invalid = self.client.post(route, self.booking_data(appointment_date="2030-02-31"))
        self.assertContains(invalid, "Enter a valid date.")
        fallback = self.client.post(route, self.booking_data(start="", load_times="1"))
        self.assertContains(fallback, "10:45")
        self.assertFalse(Appointment.objects.exists())

    def test_booking_times_include_am_or_pm_in_both_form_and_slot_lookup(self):
        for start in (time(0), time(12), time(23)):
            WeeklySlot.objects.create(doctor=self.doctor, weekday=self.day.weekday(), slot_time=start)
        self.client.force_login(self.one)
        query = {"doctor": self.doctor.pk, "date": self.day.isoformat()}
        labels = {"00:00": "12:00 AM", "10:00": "10:00 AM", "12:00": "12:00 PM", "23:00": "11:00 PM"}
        slots = self.client.get(reverse("slots"), query).json()
        booking_page = self.client.get(reverse("book_appointment"), {**query, "time": "23:00"})
        for value, label in labels.items():
            self.assertIn(value, slots["times"])
            self.assertEqual(slots["time_labels"][value], label)
            self.assertContains(booking_page, f">{label}</option>")
        self.assertContains(booking_page, '<option value="23:00" selected>11:00 PM</option>', html=True)
        response = self.client.post(reverse("book_appointment"), self.booking_data(start="23:00"))
        visit = Appointment.objects.get()
        self.assertEqual(visit.appointment_time, time(23))
        self.assertContains(self.client.get(response.url), "11:00 PM")

    @override_settings(STRIPE_ENABLED=True)
    def test_doctor_video_preference_controls_new_video_bookings(self):
        self.client.force_login(self.doctor.user)
        profile = reverse("profile")
        self.assertContains(self.client.get(profile), "Offer video visits")
        invalid = self.client.post(profile, {"action": "doctor", "fee": 2200, "offers_video": "on"})
        self.assertContains(invalid, "Enter a video fee to offer video visits.")
        self.assertRedirects(self.client.post(profile, {"action": "doctor", "fee": 2200, "video_fee": 1800}), profile)
        self.doctor.refresh_from_db()
        self.assertFalse(self.doctor.accepts_video_bookings)
        self.assertEqual(self.doctor.video_fee, 1800)

        self.client.force_login(self.one)
        booking = reverse("book_appointment")
        self.assertContains(self.client.get(booking, {"doctor": self.doctor.pk}), "Pay online")
        payload = self.booking_data(consultation_type="video", payment_method="online")
        self.assertContains(self.client.post(booking, payload), "This doctor does not offer video visits.")
        self.assertFalse(PaymentAttempt.objects.exists())

        self.client.force_login(self.doctor.user)
        self.assertRedirects(self.client.post(
            profile, {"action": "doctor", "fee": 2200, "offers_video": "on", "video_fee": 1800},
        ), profile)
        self.client.force_login(self.one)
        preview = self.client.get(booking, {"doctor": self.doctor.pk, "date": self.day.isoformat(), "type": "video"})
        self.assertContains(preview, "Video visits must be paid online.")
        self.assertEqual(preview.context["form"].initial["payment_method"], "online")
        with patch("clinic.views_visits.checkout_url", return_value="https://checkout.stripe.com/test"):
            response = self.client.post(booking, payload)
        self.assertEqual(response.url, "https://checkout.stripe.com/test")
        self.assertEqual(PaymentAttempt.objects.get().amount_minor, 180000)

    def test_check_in_distinguishes_future_booking_from_unknown_token(self):
        visit = self.visit()
        self.client.force_login(self.desk)
        route = reverse("check_in")
        future = self.client.post(route, {"token": visit.token}, follow=True)
        self.assertContains(future, "Booking found for")
        self.assertContains(future, "Check-in opens on the appointment date.")
        self.assertContains(future, visit.appointment_date.strftime("%A, %d %B %Y"))
        unknown = self.client.post(route, {"token": "CP-999999"}, follow=True)
        self.assertContains(unknown, "No appointment matches that token.")
        visit.refresh_from_db()
        self.assertIsNone(visit.checked_in_at)
        self.assertFalse(QueueEvent.objects.exists())

    def test_queue_order_permissions_notes_and_reviews(self):
        today = timezone.localdate()
        first = self.visit(day=today)
        second = self.visit(patient=self.two, day=today, start=time(10, 45))
        self.client.force_login(self.desk)
        for visit in (second, first, first):
            self.client.post(reverse("check_in"), {"token": visit.token})
        self.assertEqual(QueueEvent.objects.filter(event="check_in").count(), 2)
        self.client.force_login(self.other_doctor.user)
        self.assertEqual(self.client.post(reverse("start_consultation", args=[first.pk])).status_code, 404)
        self.client.force_login(self.doctor.user)
        self.client.post(reverse("start_consultation", args=[second.pk]))
        second.refresh_from_db()
        self.assertIsNone(second.consultation_started_at)
        self.client.post(reverse("start_consultation", args=[first.pk]))
        self.client.post(reverse("start_consultation", args=[second.pk]))
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertIsNotNone(first.consultation_started_at)
        self.assertIsNone(second.consultation_started_at)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("complete_consultation", args=[first.pk]), {"notes": "Sample follow-up notes."})
        first.refresh_from_db()
        self.assertEqual(first.status, "completed")
        self.assertEqual(first.doctor_notes, "Sample follow-up notes.")
        self.assertIn("Review", mail.outbox[-1].subject)
        self.client.force_login(self.one)
        payload = self.client.get(reverse("queue_status")).json()["visits"]
        self.assertIn(str(first.pk), payload)
        self.assertNotIn(str(second.pk), payload)
        review_url = reverse("submit_review", args=[first.pk])
        self.client.post(review_url, {"rating": 5, "title": "A helpful visit", "comment": "Easy check-in."})
        self.client.post(review_url, {"rating": 4, "title": "Duplicate", "comment": "Duplicate"})
        review = Review.objects.get(appointment=first)
        self.assertEqual(review.status, "pending")
        self.assertNotContains(self.client.get(reverse("doctor_detail", args=[self.doctor.pk])), review.title)
        self.client.force_login(self.admin)
        self.client.post(reverse("moderate_review", args=[review.pk]), {"action": "approved"})
        self.assertContains(self.client.get(reverse("doctor_detail", args=[self.doctor.pk])), review.title)
        self.client.post(reverse("moderate_review", args=[review.pk]), {"action": "hidden"})
        self.assertNotContains(self.client.get(reverse("doctor_detail", args=[self.doctor.pk])), review.title)

    def test_queue_corrections_wait_and_paid_collection(self):
        with patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 6, 6, 12))):
            today = timezone.localdate()
            missed = self.visit(day=today, start=time(10))
            waiting = self.visit(patient=self.two, day=today, start=time(10, 45), checked_in_at=timezone.now())
            first_wait = estimate_queue_wait(waiting)
            self.assertEqual(first_wait["ahead"], 0)
            self.client.force_login(self.desk)
            correction = reverse("correct_attendance", args=[missed.pk])
            self.client.post(correction, {"action": "no_show", "version": "0"})
            missed.refresh_from_db()
            self.assertEqual(missed.status, "no_show")
            self.client.post(correction, {"action": "restore", "version": "0"})
            missed.refresh_from_db()
            self.assertEqual(missed.status, "no_show")
            self.client.post(correction, {"action": "restore", "version": str(missed.queue_events.last().pk)})
            self.client.post(reverse("check_in"), {"token": missed.token})
            self.assertEqual(estimate_queue_wait(waiting)["ahead"], 1)
            missed.refresh_from_db()
            missed.consultation_started_at = timezone.now() - timedelta(minutes=46)
            missed.save(update_fields=["consultation_started_at"])
            self.assertTrue(estimate_queue_wait(waiting)["delayed"])
            collect = reverse("collect_fee", args=[waiting.pk])
            self.client.post(collect, {"amount": "20"})
            waiting.refresh_from_db()
            self.assertEqual(waiting.payment_state, "clinic_due")
            self.assertContains(self.client.get(reverse("reception"), {"cash_token": waiting.token}), "Record payment")
            self.client.post(collect, {"amount": "2200.00"})
            self.client.post(collect, {"amount": "2200.00"})
            waiting.refresh_from_db()
            self.assertEqual(waiting.payment_state, "clinic_paid")
            self.assertEqual(waiting.collected_by, self.desk)

    def test_schedule_overrides_and_rebooking(self):
        visit = self.visit()
        self.client.force_login(self.doctor.user)
        schedule = reverse("my_schedule")
        response = self.client.get(schedule, {"day": self.day.isoformat()})
        version = response.context["date_form"].initial["version"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(schedule, {"action": "date", "day": self.day.isoformat(), "version": version, "mode": "leave"})
        visit.refresh_from_db()
        self.assertEqual(visit.cancellation_reason, "leave")
        self.assertEqual(DateSchedule.objects.get(doctor=self.doctor).slot_times, [])
        self.assertEqual(mail.outbox[-1].subject, "Appointment cancelled")
        self.assertContains(self.client.get(schedule, {"day": self.day.isoformat()}), "Upcoming leave")
        self.assertContains(self.client.get(reverse("home"), {"date": self.day.isoformat()}), "Doctor on leave")
        self.assertTrue(self.client.get(reverse("slots"), {"doctor": self.doctor.pk, "date": self.day.isoformat()})
                        .json()["on_leave"])
        response = self.client.post(schedule, {"action": "date", "day": self.day.isoformat(), "version": version,
                                                 "mode": "available", "times": "11:20"})
        self.assertContains(response, "This date changed")
        weekly_version = response.context["weekly"].initial["version"]
        weekly = {str(i): "" for i in range(7)}
        weekly["0"] = "13:00, 09:00, 09:00"
        self.client.post(schedule, {"action": "weekly", "version": weekly_version, **weekly})
        self.assertEqual(list(self.doctor.weekly_slots.values_list("slot_time", flat=True)), [time(9), time(13)])
        self.client.force_login(self.desk)
        url = reverse("rebook_visit", args=[visit.pk])
        self.assertContains(self.client.get(url), visit.token)
        response = self.client.post(url, {"action": "book", **self.booking_data(doctor=self.other_doctor)})
        replacement = Appointment.objects.get(previous_appointment=visit)
        self.assertRedirects(response, reverse("appointment_slip", args=[replacement.pk]))
        self.assertEqual(replacement.booking_source, "rebooking")
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_phone_record_walk_in_and_reminder(self):
        with patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2030, 6, 6, 12))):
            today = timezone.localdate()
            WeeklySlot.objects.create(doctor=self.doctor, weekday=today.weekday(), slot_time=time(14))
            self.client.force_login(self.desk)
            desk = reverse("reception")
            response = self.client.post(f"{desk}?mode=walk_in", {
                "action": "register", "full_name": "Phone User", "phone": "+92 000 7654321",
            })
            self.assertEqual(response.status_code, 302)
            user = User.objects.get(full_name="Phone User")
            self.assertIsNone(user.email)
            self.assertFalse(user.has_usable_password())
            response = self.client.get(desk, {"q": "7654321"})
            self.assertContains(response, "Phone User")
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(f"{desk}?mode=walk_in&patient={user.pk}", {
                    "action": "book", "patient": user.pk, "doctor": self.doctor.pk,
                    "appointment_date": "2032-01-01", "appointment_time": "14:00",
                })
            visit = Appointment.objects.get(patient=user)
            self.assertEqual(visit.appointment_date, today)
            self.assertEqual(visit.booking_source, "walk_in")
            self.assertIsNotNone(visit.checked_in_at)
            self.assertEqual(EmailLog.objects.get(appointment=visit).status, "skipped")
            reminder = self.visit(day=today + timedelta(days=1))
            self.client.force_login(self.admin)
            url = reverse("reminders") + f"?date={reminder.appointment_date.isoformat()}"
            for _ in range(2):
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(url, {"visits": [reminder.pk]})
            self.assertEqual(EmailLog.objects.filter(appointment=reminder, event="reminder").count(), 1)
            self.assertEqual(mail.outbox[-1].subject, "Appointment reminder")

    def test_history_cancellation_and_staff_reschedule(self):
        visit = self.visit()
        self.client.force_login(self.doctor.user)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("reschedule_visit", args=[visit.pk]), {
                "appointment_date": self.day.isoformat(), "appointment_time": "10:45",
            })
        visit.refresh_from_db()
        self.assertEqual(visit.appointment_time, time(10, 45))
        self.assertEqual(mail.outbox[-1].subject, "Appointment rescheduled")
        self.client.force_login(self.one)
        history = reverse("appointment_history", args=[visit.pk])
        self.client.post(history, {"action": "archive"})
        self.assertContains(self.client.get(reverse("patient_dashboard"), {"view": "archive"}), "Open slip")
        self.assertNotContains(self.client.get(reverse("patient_dashboard")), "Open slip")
        self.client.post(history, {"action": "restore"})
        self.client.post(reverse("cancel_appointment", args=[visit.pk]))
        self.client.post(history, {"action": "delete"})
        self.assertEqual(self.client.get(reverse("appointment_slip", args=[visit.pk])).status_code, 404)

    def test_anonymous_thread_ownership_specialty_and_moderation(self):
        route = reverse("ask_question")
        payload = {"title": "My first visit?", "details": "Fictional question", "gender": "Other",
                   "age": 33, "specialty": self.specialty.pk, "notification_email": "guest@example.test"}
        self.assertRedirects(self.client.post(route, payload), reverse("questions") + "?mine=1")
        self.assertContains(self.client.post(route, payload), "Please wait")
        question = Question.objects.get()
        url = reverse("question_thread", args=[question.pk])
        self.assertContains(self.client.get(url), "Awaiting approval")
        self.assertEqual(Client().get(url).status_code, 404)
        staff = Client()
        staff.force_login(self.admin)
        staff.post(reverse("moderate_question", args=[question.pk]), {"action": "approved"})
        other = Client()
        other.force_login(self.other_doctor.user)
        self.assertEqual(other.post(url, {"action": "reply", "answer": "Other specialty"}).status_code, 404)
        other.force_login(self.doctor.user)
        with self.captureOnCommitCallbacks(execute=True):
            other.post(url, {"action": "reply", "answer": "Bring your token.", "offer": True})
        self.assertEqual(mail.outbox[-1].to, ["guest@example.test"])
        self.assertEqual(Client().post(url, {"action": "follow", "message": "Impersonation"}).status_code, 403)
        self.assertRedirects(self.client.post(url, {"action": "follow", "message": "Thanks for responding."}), url)
        thread = Client().get(url)
        self.assertContains(thread, "Doctor answer")
        self.assertContains(thread, "Patient follow-up")
        self.assertContains(thread, "Thanks for responding.")
        self.assertNotContains(thread, "guest@example.test")
        self.assertContains(Client().get(reverse("questions")), "1 doctor answer")
        staff.post(reverse("moderate_reply", args=["follow", FollowUp.objects.get().pk]), {"action": "rejected"})
        self.assertNotContains(Client().get(url), "Thanks for responding.")
        self.assertEqual(Answer.objects.count(), 1)

    def test_admin_staff_specialty_and_doctor_management(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("specialties"), {"name": "Dentistry"})
        self.assertRedirects(response, reverse("specialties"))
        dentist = Specialty.objects.get(name="Dentistry")
        account = {"email": "newstaff@example.test", "full_name": "New Staff", "phone": "0001234567",
                   "password1": self.password, "password2": self.password}
        self.assertRedirects(self.client.post(reverse("add_receptionist"), account), reverse("operations"))
        self.assertEqual(User.objects.get(email=account["email"]).role, "receptionist")
        payload = {**account, "email": "dentist@example.test", "full_name": "Dr. Dentist", "specialty": dentist.pk,
                   "qualification": "BDS", "experience_years": 3, "fee": 3500, "gender": "Female"}
        self.assertRedirects(self.client.post(reverse("add_doctor"), payload), reverse("operations"))
        doctor = Doctor.objects.get(user__email="dentist@example.test")
        self.client.post(reverse("edit_specialty", args=[dentist.pk]), {"action": "delete"})
        self.assertTrue(Specialty.objects.filter(pk=dentist.pk).exists())
        response = self.client.post(reverse("doctor_timing", args=[doctor.pk]), {
            "queue_min_minutes": 60, "queue_max_minutes": 30,
        })
        self.assertContains(response, "The maximum must be at least the minimum.")
        self.client.post(reverse("delete_doctor", args=[doctor.pk]))
        self.assertFalse(Doctor.objects.filter(pk=doctor.pk).exists())

    @override_settings(STRIPE_ENABLED=True, STRIPE_WEBHOOK_SECRET="whsec_local_verification")
    def test_stripe_signed_event_reconciliation_and_duplicate_delivery(self):
        hold = create_booking(patient=self.one, doctor=self.doctor, day=self.day, start=time(10), reason="Private",
                              actor=self.one, visit_type="video", hold=True)
        self.client.force_login(self.two)
        self.assertEqual(self.client.get(reverse("payment_status", args=[hold.reference])).status_code, 404)
        availability = self.client.get(reverse("slots"), {"doctor": self.doctor.pk, "date": self.day.isoformat()})
        self.assertNotIn("10:00", availability.json()["times"])
        event_object = {
            "id": "cs_test_verified", "object": "checkout.session", "mode": "payment", "currency": "pkr",
            "amount_total": 180000, "status": "complete", "payment_status": "paid",
            "payment_intent": "pi_test_verified", "metadata": {"carepulse_checkout": hold.reference},
        }
        path = reverse("stripe_webhook")
        self.assertEqual(self.client.post(path, b"{}", content_type="application/json").status_code, 400)
        invalid = {**event_object, "amount_total": 1}
        self.assertEqual(self.send_stripe_event(path, invalid).status_code, 400)
        self.assertFalse(Appointment.objects.exists())
        for _ in range(2):
            self.assertEqual(self.send_stripe_event(path, event_object).status_code, 200)
        hold.refresh_from_db()
        self.assertEqual(hold.state, "paid")
        self.assertEqual(Appointment.objects.count(), 1)
        visit = hold.appointment
        self.assertEqual(visit.payment_state, "online_paid")
        self.assertTrue(visit.jitsi_link.startswith(settings.JITSI_URL))
        self.client.force_login(self.one)
        self.assertContains(self.client.get(reverse("appointment_slip", args=[visit.pk])), "Join video consultation")
        with patch("django.utils.timezone.now", return_value=visit.starts_at - timedelta(minutes=30)):
            self.client.post(reverse("video_check_in", args=[visit.pk]))
        visit.refresh_from_db()
        self.assertIsNotNone(visit.checked_in_at)

    @override_settings(STRIPE_ENABLED=True)
    def test_stripe_return_verifies_and_displays_card_decline(self):
        import stripe

        attempt = create_booking(patient=self.one, doctor=self.doctor, day=self.day, start=time(10), reason="",
                                 actor=self.one, hold=True)
        attempt.session_id = "cs_test_verification"
        attempt.save(update_fields=["session_id"])
        self.client.force_login(self.one)
        url = reverse("payment_status", args=[attempt.reference])
        returned = url + "?checkout=success"
        self.assertContains(self.client.get(returned), "Verifying your payment")
        self.assertFalse(Appointment.objects.exists())

        session = {
            "id": attempt.session_id, "metadata": {"carepulse_checkout": attempt.reference},
            "mode": "payment", "currency": "pkr", "amount_total": attempt.amount_minor,
        }
        declined = stripe.StripeObject.construct_from({
            **session, "status": "open", "payment_status": "unpaid",
            "payment_intent": {"id": "pi_test_verification", "last_payment_error": {"code": "card_declined"}},
        }, None)
        with patch("stripe.checkout.Session.retrieve", return_value=declined):
            page = self.client.post(url + "?returned=1", {"action": "refresh"})
        self.assertContains(page, "Payment declined")
        self.assertContains(page, "Try another card")
        self.assertFalse(Appointment.objects.exists())

        accepted = stripe.StripeObject.construct_from({
            **session, "status": "complete", "payment_status": "paid", "payment_intent": {"id": "pi_test_verification"},
        }, None)
        with patch("stripe.checkout.Session.retrieve", return_value=accepted):
            page = self.client.post(returned, {"action": "refresh"})
        self.assertContains(page, "Payment verified")
        self.assertContains(page, "Open appointment slip")
        self.assertContains(page, "Your confirmation email is queued.")
        visit = Appointment.objects.get()
        self.assertEqual(visit.payment_state, "online_paid")
        log = EmailLog.objects.get(appointment=visit, event="confirmation")
        log.status, log.detail = "sent", "Accepted by the SMTP server."
        log.save(update_fields=["status", "detail"])
        self.assertContains(self.client.get(returned), "Sent to your email address.")
        log.status, log.detail = "failed", ""
        log.save(update_fields=["status", "detail"])
        self.assertContains(self.client.get(returned), "The email could not be sent.")

    def send_stripe_event(self, url, stripe_object):
        body = json.dumps({"object": "event", "id": "evt_checkout_test", "type": "checkout.session.completed",
                           "data": {"object": stripe_object}}).encode()
        stamp = str(int(datetime.now().timestamp()))
        signature = hmac.new(settings.STRIPE_WEBHOOK_SECRET.encode(), stamp.encode() + b"." + body,
                             hashlib.sha256).hexdigest()
        return Client(enforce_csrf_checks=True).post(url, body, content_type="application/json",
                                                   HTTP_STRIPE_SIGNATURE=f"t={stamp},v1={signature}")

    def test_online_cancellation_refund_threshold_and_idempotent_state(self):
        self.client.force_login(self.one)
        eligible = self.visit(payment_state="online_paid")
        payment = PaymentAttempt.objects.create(
            appointment=eligible, doctor=self.doctor, patient=self.one, visit_date=self.day, visit_time=time(10),
            visit_type="clinic", amount_minor=220000, intent_id="pi_eligible", state="paid",
            expires_at=timezone.now() + timedelta(minutes=35),
        )
        with patch("clinic.views_visits.try_refund") as send_refund:
            with patch("django.utils.timezone.now", return_value=eligible.starts_at - timedelta(hours=2)):
                with self.captureOnCommitCallbacks(execute=True):
                    for _ in range(2):
                        self.client.post(reverse("cancel_appointment", args=[eligible.pk]))
            send_refund.assert_called_once_with(payment.pk)
        payment.refresh_from_db()
        eligible.refresh_from_db()
        self.assertEqual(payment.state, "refund_pending")
        self.assertEqual(eligible.payment_state, "refund_pending")
        for _ in range(2):
            record_refund({"id": "re_success", "status": "succeeded", "currency": "pkr",
                           "amount": 220000, "payment_intent": "pi_eligible"}, payment.pk)
        eligible.refresh_from_db()
        self.assertEqual(eligible.payment_state, "refunded")
        late = self.visit(start=time(10, 45), payment_state="online_paid")
        with patch("django.utils.timezone.now", return_value=late.starts_at - timedelta(minutes=119, seconds=59)):
            self.client.post(reverse("cancel_appointment", args=[late.pk]))
        late.refresh_from_db()
        self.assertEqual(late.status, "cancelled")
        self.assertEqual(late.payment_state, "online_paid")

    def test_a_paid_checkout_cannot_reclaim_a_released_hold(self):
        hold = create_booking(patient=self.one, doctor=self.doctor, day=self.day, start=time(10), reason="",
                              actor=self.one, hold=True)
        hold.state, hold.released_at = "expired", timezone.now()
        hold.save(update_fields=["state", "released_at"])
        with patch("clinic.payments.issue_refund") as refund:
            reconcile_session({
                "id": "cs_test_late", "metadata": {"carepulse_checkout": hold.reference},
                "mode": "payment", "currency": "pkr", "amount_total": hold.amount_minor,
                "payment_status": "paid", "status": "complete", "payment_intent": "pi_test_late",
            })
        hold.refresh_from_db()
        refund.assert_called_once_with(hold.pk)
        self.assertEqual(hold.state, "refund_pending")
        self.assertIsNone(hold.appointment_id)

    @override_settings(CLOUDINARY_ENABLED=False)
    def test_photo_validation_and_disabled_storage_preserve_profile(self):
        from PIL import Image

        self.client.force_login(self.admin)
        route = reverse("edit_doctor", args=[self.doctor.pk])
        payload = {"email": self.doctor.user.email, "full_name": self.doctor.user.full_name,
                   "phone": "1234567890", "specialty": self.specialty.pk, "qualification": "MBBS",
                   "fee": 2200, "video_fee": 1800, "experience_years": 2}
        response = self.client.post(route, {**payload, "photo": SimpleUploadedFile("bogus.png", b"bad")})
        self.assertContains(response, "Upload a valid image")
        pixels = BytesIO()
        Image.new("RGB", (24, 24), "white").save(pixels, "PNG")
        response = self.client.post(route, {**payload, "photo": SimpleUploadedFile("pixel.png", pixels.getvalue())})
        self.assertContains(response, "Doctor photo storage is unavailable")
        self.doctor.refresh_from_db()
        self.assertEqual(self.doctor.photo_url, "")

    def test_consultation_is_final_across_sessions_and_midnight(self):
        yesterday = timezone.localdate() - timedelta(days=1)
        visit = self.visit(day=yesterday, checked_in_at=timezone.now() - timedelta(hours=2),
                           consultation_started_at=timezone.now() - timedelta(hours=1))
        complete = reverse("complete_consultation", args=[visit.pk])
        cancel = reverse("cancel_appointment", args=[visit.pk])
        slip = reverse("appointment_slip", args=[visit.pk])
        self.client.force_login(self.one)
        self.client.post(cancel)
        self.assertEqual(self.client.post(complete).status_code, 403)
        self.client.force_login(self.other_doctor.user)
        self.assertEqual(self.client.post(complete).status_code, 404)
        self.client.force_login(self.doctor.user)
        self.client.post(complete, {"notes": "x" * 10001})
        visit.refresh_from_db()
        self.assertEqual(visit.status, "booked")
        self.client.post(complete, {"notes": "Final notes"})
        self.client.post(complete, {"notes": "Duplicate"})
        self.assertEqual(EmailLog.objects.filter(event="review").count(), 1)
        self.assertNotContains(self.client.get(reverse("doctor_dashboard")), "Complete and save notes")
        for user in (self.one, self.doctor.user, self.admin):
            self.client.force_login(user)
            self.client.post(cancel)
            self.assertNotContains(self.client.get(slip), "Cancel appointment")
            self.assertContains(self.client.get(slip), "Final notes")
        self.client.force_login(self.desk)
        self.assertNotContains(self.client.get(slip), "Final notes")
        self.client.force_login(self.two)
        self.assertEqual(self.client.get(slip).status_code, 404)
        self.assertEqual(self.client.post(cancel).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(cancel).status_code, 302)
        self.client.force_login(self.one)
        self.assertContains(self.client.get(reverse("patient_dashboard")), "Completed")
        self.assertEqual(self.client.get(reverse("queue_status")).json()["visits"][str(visit.pk)]["state"], "Completed")
        visit.refresh_from_db()
        self.assertEqual(visit.status, "completed")
        self.assertIsNotNone(visit.consultation_finished_at)
        self.assertFalse(visit.cancellation_reason)

    def test_history_removal_does_not_cancel_a_booking(self):
        visit = self.visit()
        self.client.force_login(self.one)
        self.client.post(reverse("appointment_history", args=[visit.pk]), {"action": "delete"})
        visit.refresh_from_db()
        self.assertEqual(visit.status, "booked")
        self.assertFalse(visit.patient_deleted)

    def test_staff_deletion_preserves_completed_consultations_and_payments(self):
        visit = self.visit(status="completed", doctor_notes="Keep this record")
        self.client.force_login(self.admin)
        self.client.post(reverse("appointment_history", args=[visit.pk]), {"action": "delete"})
        self.client.post(reverse("remove_patient", args=[self.one.pk]))
        self.client.post(reverse("delete_doctor", args=[self.doctor.pk]))
        self.assertTrue(Appointment.objects.filter(pk=visit.pk, doctor_notes="Keep this record").exists())

    def test_booking_directory_respects_patient_conflicts(self):
        self.visit(doctor=self.other_doctor)
        self.client.force_login(self.one)
        response = self.client.get(reverse("doctor_detail", args=[self.doctor.pk]), {"date": self.day})
        self.assertNotIn(time(10), response.context["times"])
        self.assertIn(time(10, 45), response.context["times"])
        self.assertIn(time(10), Client().get(response.request["PATH_INFO"], {"date": self.day}).context["times"])

    def test_video_replacement_requires_an_available_video_doctor(self):
        from django.core.exceptions import ValidationError
        previous = self.visit(status="cancelled", cancellation_reason="leave", consultation_type="video",
                              payment_state="online_paid")
        self.other_doctor.offers_video = False
        self.other_doctor.save()
        with self.assertRaises(ValidationError):
            create_booking(patient=self.one, doctor=self.other_doctor, day=self.day, start=time(10),
                           reason="", actor=self.desk, source="rebooking", previous=previous)

    def test_refund_mismatch_cannot_mark_full_refund(self):
        visit = self.visit(status="cancelled", payment_state="refund_pending")
        payment = PaymentAttempt.objects.create(
            appointment=visit, doctor=self.doctor, patient=self.one, visit_date=self.day, visit_time=time(10),
            visit_type="clinic", amount_minor=220000, intent_id="pi_same", state="refund_pending",
            expires_at=timezone.now())
        for fields in [{"amount": 1}, {"currency": "usd"}, {"payment_intent": "pi_other"}]:
            record_refund({"id": "re_partial", "status": "succeeded", "amount": 220000,
                           "currency": "pkr", "payment_intent": "pi_same", **fields}, payment.pk)
            payment.refresh_from_db()
            self.assertEqual(payment.state, "refund_pending")
        visit.refresh_from_db()
        self.assertEqual(visit.payment_state, "refund_pending")

    def test_email_timeout_retry_and_duplicate_delivery(self):
        from .mail import deliver_visit_email
        visit = self.visit()
        log = EmailLog.objects.create(appointment=visit, event="confirmation")
        with patch("clinic.mail.send_clinic_email", side_effect=TimeoutError), self.assertLogs("clinic.mail"):
            deliver_visit_email(log.pk)
        log.refresh_from_db()
        self.assertEqual(log.status, "failed")
        self.client.force_login(self.admin)
        for _ in range(2):
            self.client.post(reverse("reminders"), {"retry": log.pk})
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(visit.token, mail.outbox[0].body)

    def test_cloudinary_timeout_and_success(self):
        from .photos import upload_photo
        from django.core.exceptions import ValidationError
        with patch("clinic.photos.cloudinary_uploader") as provider:
            provider.return_value.upload.side_effect = TimeoutError
            with self.assertRaises(ValidationError), self.assertLogs("clinic.photos"):
                upload_photo(BytesIO())
            provider.return_value.upload.side_effect = None
            provider.return_value.upload.return_value = {"secure_url": "https://example.test/a.jpg", "public_id": "a"}
            self.assertEqual(upload_photo(BytesIO()), ("https://example.test/a.jpg", "a"))

    def test_unstarted_completion_invalid_and_no_unrelated_write(self):
        visit = self.visit()
        self.client.force_login(self.doctor.user)
        self.client.post(reverse("complete_consultation", args=[visit.pk]), {"notes": "Not valid"})
        visit.refresh_from_db()
        self.assertEqual(visit.status, "booked")
        self.assertFalse(visit.doctor_notes)
        self.assertFalse(EmailLog.objects.exists())

    def test_private_pages_and_expired_session(self):
        visit = self.visit(reason="Private symptom")
        self.client.force_login(self.one)
        path = reverse("appointment_slip", args=[visit.pk])
        for route in [path, reverse("patient_dashboard"), reverse("profile")]:
            self.assertIn("no-store", self.client.get(route)["Cache-Control"])
        self.client.logout()
        response = self.client.get(path, follow=True)
        self.assertNotContains(response, "Private symptom")
        self.assertContains(response, "Sign in to CarePulse")

    def test_database_blocks_inconsistent_consultation_updates(self):
        from django.db import IntegrityError, transaction
        visit = self.visit()
        for values in [{"consultation_finished_at": timezone.now()},
                       {"consultation_started_at": timezone.now()},
                       {"status": "cancelled", "consultation_started_at": timezone.now(),
                        "checked_in_at": timezone.now()}]:
            with self.assertRaises(IntegrityError), transaction.atomic():
                Appointment.objects.filter(pk=visit.pk).update(**values)
        visit.refresh_from_db()
        self.assertEqual(visit.queue_state, "Awaiting check-in")

    def test_reminders_skip_past_and_active_visits(self):
        from .mail import deliver_visit_email
        now = timezone.now()
        past = self.visit(day=timezone.localdate() - timedelta(days=1))
        current = self.visit(checked_in_at=now, consultation_started_at=now)
        for visit in [past, current]:
            log = EmailLog.objects.create(appointment=visit, event="reminder")
            deliver_visit_email(log.pk)
            log.refresh_from_db()
            self.assertEqual(log.status, "skipped")
        self.assertFalse(mail.outbox)

    def test_disabled_doctor_cannot_accept_new_bookings(self):
        from django.core.exceptions import ValidationError
        self.doctor.user.is_active = False
        self.doctor.user.save(update_fields=["is_active"])
        self.client.force_login(self.one)
        self.assertEqual(self.client.get(reverse("doctor_detail", args=[self.doctor.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("slots"), {"doctor": self.doctor.pk, "date": self.day}).status_code, 404)
        self.client.post(reverse("book_appointment"), self.booking_data())
        with self.assertRaises(ValidationError):
            create_booking(patient=self.one, doctor=self.doctor, day=self.day, start=time(10), reason="", actor=self.one)
        self.assertFalse(Appointment.objects.exists())

    @override_settings(STRIPE_ENABLED=True)
    def test_checkout_timeout_release_and_retry(self):
        self.client.force_login(self.one)
        with patch("clinic.views_visits.checkout_url", side_effect=TimeoutError), self.assertLogs("clinic.views_visits"):
            self.client.post(reverse("book_appointment"), self.booking_data(payment_method="online"))
        attempt = PaymentAttempt.objects.get()
        url = reverse("payment_status", args=[attempt.reference])
        self.assertFalse(Appointment.objects.exists())
        self.assertEqual(attempt.state, "open")
        for _ in range(2):
            self.client.post(url, {"action": "cancel"})
        attempt.refresh_from_db()
        self.assertEqual(attempt.state, "expired")
        self.assertIsNotNone(attempt.released_at)
        self.client.post(reverse("book_appointment"), self.booking_data())
        self.assertEqual(Appointment.objects.count(), 1)

    def test_paid_rebooking_shows_updated_details_and_preserves_single_payment(self):
        previous = self.visit(status="cancelled", cancellation_reason="leave", payment_state="online_paid")
        attempt = PaymentAttempt.objects.create(
            appointment=previous, doctor=self.doctor, patient=self.one, visit_date=self.day, visit_time=time(10),
            visit_type="clinic", amount_minor=220000, intent_id="pi_rebook", state="paid", expires_at=timezone.now())
        replacement = create_booking(patient=self.one, doctor=self.other_doctor, day=self.day, start=time(10, 45),
                                     reason="", actor=self.desk, source="rebooking", previous=previous)
        attempt.refresh_from_db()
        self.assertEqual(attempt.appointment, replacement)
        self.assertEqual(attempt.visit_time, time(10))
        self.client.force_login(self.one)
        page = self.client.get(reverse("payment_status", args=[attempt.reference]))
        self.assertContains(page, "10:45 AM")
        self.assertContains(page, self.other_doctor.user.full_name)
        self.assertEqual(PaymentAttempt.objects.count(), 1)

    def test_patient_cannot_change_role_or_post_to_staff_actions(self):
        self.client.force_login(self.one)
        self.client.post(reverse("profile"), {"action": "account", "full_name": "Updated Patient",
                         "phone": "123456789", "email": self.one.email, "role": "admin", "is_staff": True})
        self.one.refresh_from_db()
        self.assertEqual(self.one.full_name, "Updated Patient")
        self.assertEqual(self.one.role, "patient")
        self.assertFalse(self.one.is_staff)
        for name in ["operations", "reminders", "reception", "add_doctor", "add_receptionist", "my_schedule"]:
            self.assertEqual(self.client.post(reverse(name)).status_code, 403)

    def test_default_favicon_resolves_to_existing_clinic_asset(self):
        from django.contrib.staticfiles import finders
        self.assertRedirects(self.client.get("/favicon.ico"), "/static/clinic/images/carepulse-mark.svg",
                             fetch_redirect_response=False)
        self.assertTrue(finders.find("clinic/images/carepulse-mark.svg"))

    def test_admin_upcoming_reminders_filter_send_and_resend_once(self):
        first = self.visit()
        second = self.visit(patient=self.two, start=time(11, 30))
        self.visit(day=self.day + timedelta(days=1), status="cancelled")
        self.visit(day=timezone.localdate() - timedelta(days=1))
        self.client.force_login(self.admin)
        route = reverse("reminders")
        listing = self.client.get(route)
        self.assertEqual(list(listing.context["visits"]), [first, second])
        self.assertContains(listing, self.one.email)
        self.assertContains(listing, first.token)
        self.assertContains(listing, "10:00 AM")
        self.assertNotContains(self.client.get(route, {"q": self.two.email}), first.token)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(route, {"send": first.pk, "visits": [second.pk]})
        self.assertEqual(mail.outbox[0].to, [self.one.email])
        self.assertIn(first.token, mail.outbox[0].body)
        previous = EmailLog.objects.get().pk
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(route, {"visits": [first.pk, second.pk]})
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[1].to, [self.two.email])
        for _ in range(2):
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(route, {"resend_visit": first.pk, f"last_{first.pk}": previous})
        self.assertEqual(len(mail.outbox), 3)

    def test_reminders_exclude_invalid_recipients(self):
        phone = User.objects.create_user(None, full_name="Phone patient", phone="123456789")
        missing = self.visit(patient=phone)
        cancelled = self.visit(status="cancelled")
        active = self.visit(start=time(11), checked_in_at=timezone.now(), consultation_started_at=timezone.now())
        self.client.force_login(self.admin)
        route = reverse("reminders")
        self.assertContains(self.client.get(route), "No email on file")
        self.client.post(route, {"visits": [missing.pk, cancelled.pk, active.pk]})
        self.assertFalse(EmailLog.objects.exists())
        self.assertFalse(mail.outbox)
