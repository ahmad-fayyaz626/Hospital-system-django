from datetime import time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from clinic.models import Answer, Appointment, Doctor, Question, Review, Specialty, User, WeeklySlot

DEMO_PASSWORD = "CarePulseDemo!2026"


class Command(BaseCommand):
    help = "Create fictional local demo accounts, booking hours, queue entries, and public content."

    @transaction.atomic
    def handle(self, *args, **options):
        from django.conf import settings

        if not settings.DEBUG:
            raise CommandError("Demo data can only be loaded in development mode.")
        accounts = {}
        for address, name, role in [
            ("admin", "Amina Malik", "admin"), ("reception", "Bilal Raza", "receptionist"),
            ("doctor", "Dr. Sara Khan", "doctor"), ("doctor2", "Dr. Hamza Iqbal", "doctor"),
            ("doctor3", "Dr. Hira Abbas", "doctor"), ("patient", "Ali Ahmed", "patient"),
            ("patient2", "Noor Hassan", "patient"), ("patient3", "Mina Khan", "patient"),
        ]:
            email = f"{address}@carepulse.example"
            user, created = User.objects.get_or_create(email=email, defaults={
                "full_name": name, "role": role, "phone": "+92 000 0000000",
                "is_staff": role == "admin", "is_superuser": role == "admin",
            })
            if not created and user.role != role:
                raise CommandError(f"The demo address {email} is already in use with a different role.")
            if created:
                user.set_password(DEMO_PASSWORD)
                user.save(update_fields=["password"])
            accounts[address] = user

        specialties = {}
        for name in ("Cardiology", "Dermatology", "Neurology", "Orthopedics", "Pediatrics",
                     "General Medicine", "Dentistry", "Ophthalmology"):
            specialties[name], _ = Specialty.objects.get_or_create(name=name)
        doctors = {}
        for address, specialty, degree, experience, fee, video, gender, bio in [
            ("doctor", "General Medicine", "MBBS, FCPS", 12, "2200", "1800", "Female",
             "Dr. Sara Khan provides general consultations and follow-up care for adults."),
            ("doctor2", "Dermatology", "MBBS, FCPS Dermatology", 8, "3000", "2400", "Male",
             "Dr. Hamza Iqbal offers consultations for skin, hair, and nail concerns."),
            ("doctor3", "Pediatrics", "MBBS, FCPS Pediatrics", 10, "2600", None, "Female",
             "Dr. Hira Abbas offers consultations for children and their families."),
        ]:
            doctor, created = Doctor.objects.get_or_create(user=accounts[address], defaults={
                "specialty": specialties[specialty], "qualification": degree, "experience_years": experience,
                "fee": Decimal(fee), "video_fee": Decimal(video) if video else None, "gender": gender,
                "offers_video": video is not None,
                "credentials_verified": True, "biography": bio,
            })
            doctors[address] = doctor
            if created:
                WeeklySlot.objects.bulk_create([
                    WeeklySlot(doctor=doctor, weekday=weekday, slot_time=time(hour, minute))
                    for weekday in range(7) for hour, minute in [(9, 0), (9, 45), (10, 30), (13, 0), (15, 0), (16, 0), (17, 0)]
                ])

        now = timezone.localtime()
        today, tomorrow = now.date(), now.date() + timedelta(days=1)
        sara, hamza = doctors["doctor"], doctors["doctor2"]
        patient = accounts["patient"]

        upcoming, _ = Appointment.objects.get_or_create(
            patient=patient, doctor=sara, appointment_date=tomorrow, appointment_time=time(9),
            defaults={"booked_fee": sara.fee, "reason": "General consultation", "booked_by": patient},
        )
        completed, _ = Appointment.objects.get_or_create(
            patient=patient, doctor=hamza, appointment_date=today - timedelta(days=3), appointment_time=time(14),
            defaults={"status": "completed", "booked_fee": hamza.fee, "payment_state": "clinic_paid",
                      "doctor_notes": "Fictional demo notes for the completed consultation."},
        )
        for address, offset in [("patient2", 2), ("patient3", 1)]:
            start = max((now - timedelta(minutes=offset)).time(), time(0, offset)).replace(second=0, microsecond=0)
            if Appointment.objects.filter(doctor=sara, appointment_date=today, booking_source="walk_in",
                                          patient=accounts[address]).exists():
                continue
            if Appointment.objects.filter(doctor=sara, appointment_date=today, appointment_time=start,
                                          status__in=["booked", "completed"]).exists():
                continue
            Appointment.objects.create(patient=accounts[address], doctor=sara, appointment_date=today,
                                       appointment_time=start, booked_fee=sara.fee, booking_source="walk_in",
                                       booked_by=accounts["reception"], checked_in_at=now,
                                       checked_in_by=accounts["reception"])

        question, _ = Question.objects.get_or_create(title="What should I bring to my first visit?", defaults={
            "specialty": sara.specialty, "details": "I booked my first general consultation. How should I prepare?",
            "age": 28, "gender": "Prefer not to say", "owner": patient, "status": "approved",
        })
        Answer.objects.get_or_create(question=question, doctor=sara, defaults={
            "answer": "Bring your appointment token and any records you would like to discuss with the clinic.",
            "offer": False,
        })
        Review.objects.get_or_create(appointment=completed, defaults={
            "doctor": hamza, "patient": patient, "rating": 5, "title": "Clear and helpful consultation",
            "comment": "Booking was straightforward, and the doctor took time to answer my questions.",
            "status": "approved",
        })
        self.stdout.write(self.style.SUCCESS("Fictional demo data is ready."))
        self.stdout.write(f"Demo password: {DEMO_PASSWORD}")
        self.stdout.write("Sign in as patient, doctor, reception, or admin at @carepulse.example.")
        self.stdout.write(f"Tomorrow's patient token: {upcoming.token}")
