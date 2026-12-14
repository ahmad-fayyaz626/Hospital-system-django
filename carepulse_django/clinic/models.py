import secrets
from datetime import datetime
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone


class UserManager(BaseUserManager):
    use_in_migrations = True

    def create_user(self, email, password=None, **fields):
        user = self.model(email=self.normalize_email(email).lower() if email else None, **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **fields):
        if not email:
            raise ValueError("A superuser needs an email address.")
        fields.update(role=User.Role.ADMIN, is_staff=True, is_superuser=True)
        return self.create_user(email, password, **fields)


class User(AbstractUser):
    class Role(models.TextChoices):
        PATIENT = "patient", "Patient"
        DOCTOR = "doctor", "Doctor"
        ADMIN = "admin", "Administrator"
        RECEPTION = "receptionist", "Receptionist"

    username = None
    first_name = None
    last_name = None
    email = models.EmailField(max_length=150, unique=True, null=True, blank=True)
    full_name = models.CharField(max_length=100)
    phone = models.CharField(max_length=20, blank=True)
    role = models.CharField(max_length=16, choices=Role, default=Role.PATIENT)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]
    objects = UserManager()

    def __str__(self):
        return self.full_name

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split()[0]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower() if self.email else None
        super().save(*args, **kwargs)


class Specialty(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Doctor(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="doctor")
    specialty = models.ForeignKey(Specialty, on_delete=models.PROTECT)
    qualification = models.CharField(max_length=150)
    experience_years = models.PositiveSmallIntegerField(default=0)
    fee = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    offers_video = models.BooleanField(default=False, verbose_name="Offer video visits")
    video_fee = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(1)])
    gender = models.CharField(max_length=24, blank=True)
    biography = models.TextField(blank=True)
    credentials_verified = models.BooleanField(default=False)
    queue_min_minutes = models.PositiveSmallIntegerField(default=30)
    queue_max_minutes = models.PositiveSmallIntegerField(default=45)
    photo_url = models.URLField(blank=True, max_length=512)
    photo_public_id = models.CharField(max_length=255, blank=True)

    @property
    def accepts_video_bookings(self):
        return self.offers_video and self.video_fee is not None and self.video_fee >= 1

    @property
    def portrait_url(self):
        """Use the original clinic's face-centered crop for Cloudinary portraits."""
        url = urlsplit(self.photo_url)
        prefix, separator, asset = url.path.partition("/image/upload/")
        if url.hostname == "res.cloudinary.com" and separator and asset:
            crop = "c_fill,g_face,w_240,h_240,f_auto,q_auto/"
            if not asset.startswith(crop):
                return urlunsplit(url._replace(path=prefix + separator + crop + asset))
        return self.photo_url

    class Meta:
        ordering = ["user__full_name"]

    def __str__(self):
        return f"{self.user.full_name} · {self.specialty}"


class WeeklySlot(models.Model):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="weekly_slots")
    weekday = models.PositiveSmallIntegerField(validators=[MaxValueValidator(6)])
    slot_time = models.TimeField()

    class Meta:
        ordering = ["weekday", "slot_time"]
        constraints = [models.UniqueConstraint(fields=["doctor", "weekday", "slot_time"], name="unique_weekly_slot")]


class DateSchedule(models.Model):
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="date_schedules")
    schedule_date = models.DateField()
    # An empty list represents leave. A missing row uses the weekly schedule.
    slot_times = models.JSONField(default=list, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["doctor", "schedule_date"], name="unique_date_schedule")]


class Appointment(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked", "Booked"
        CANCELLED = "cancelled", "Cancelled"
        COMPLETED = "completed", "Completed"
        NO_SHOW = "no_show", "Missed"

    class Payment(models.TextChoices):
        CLINIC_DUE = "clinic_due", "Pay at reception"
        CLINIC_PAID = "clinic_paid", "Paid at reception"
        ONLINE_PAID = "online_paid", "Paid online"
        REFUND_PENDING = "refund_pending", "Refund pending"
        REFUNDED = "refunded", "Refunded"

    class VisitType(models.TextChoices):
        CLINIC = "clinic", "In clinic"
        VIDEO = "video", "Video visit"

    patient = models.ForeignKey(User, on_delete=models.PROTECT, related_name="appointments")
    doctor = models.ForeignKey(Doctor, on_delete=models.PROTECT, related_name="appointments")
    appointment_date = models.DateField()
    appointment_time = models.TimeField()
    consultation_type = models.CharField(max_length=6, choices=VisitType, default=VisitType.CLINIC)
    status = models.CharField(max_length=10, choices=Status, default=Status.BOOKED)
    reason = models.CharField(max_length=255, blank=True)
    doctor_notes = models.TextField(blank=True)
    cancellation_reason = models.CharField(max_length=12, blank=True, choices=[
        ("doctor", "Cancelled by the doctor"), ("leave", "Doctor on leave"),
        ("hours", "Doctor’s hours changed"), ("patient", "Cancelled by the patient"),
        ("staff", "Cancelled by clinic staff"),
    ])
    previous_appointment = models.OneToOneField("self", null=True, blank=True, on_delete=models.SET_NULL,
                                                related_name="replacement")
    booked_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    booking_source = models.CharField(max_length=10, default="online", choices=[
        ("online", "Online"), ("phone", "Phone"), ("walk_in", "Walk-in"), ("rebooking", "Rebooking"),
    ])
    booked_fee = models.DecimalField(max_digits=10, decimal_places=2)
    payment_state = models.CharField(max_length=16, choices=Payment, default=Payment.CLINIC_DUE)
    collected_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    collected_at = models.DateTimeField(null=True, blank=True)
    patient_archived = models.BooleanField(default=False)
    patient_deleted = models.BooleanField(default=False)
    removed_from_caseload = models.BooleanField(default=False)
    checked_in_at = models.DateTimeField(null=True, blank=True)
    checked_in_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    consultation_started_at = models.DateTimeField(null=True, blank=True)
    consultation_finished_at = models.DateTimeField(null=True, blank=True)
    room_key = models.CharField(max_length=48, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-appointment_date", "-appointment_time", "-id"]
        indexes = [models.Index(fields=["doctor", "appointment_date", "status"])]
        constraints = [
            models.UniqueConstraint(fields=["doctor", "appointment_date", "appointment_time"],
                                    condition=Q(status__in=["booked", "completed"]), name="doctor_slot_occupied"),
            models.UniqueConstraint(fields=["patient", "appointment_date", "appointment_time"],
                                    condition=Q(status__in=["booked", "completed"]), name="patient_slot_occupied"),
            # Historical completed visits may have no timestamps. Recorded times must agree with status.
            models.CheckConstraint(
                condition=(Q(consultation_started_at__isnull=True, consultation_finished_at__isnull=True)
                           | Q(status="booked", checked_in_at__isnull=False,
                               consultation_started_at__isnull=False, consultation_finished_at__isnull=True)
                           | Q(status="completed", checked_in_at__isnull=False, consultation_started_at__isnull=False,
                               consultation_finished_at__gte=models.F("consultation_started_at"),
                               consultation_finished_at__isnull=False)),
                name="consistent_consultation_times",
            ),
            models.UniqueConstraint(fields=["doctor"], condition=Q(status="booked", consultation_started_at__isnull=False),
                                    name="one_active_consultation"),
        ]

    @property
    def starts_at(self):
        return timezone.make_aware(datetime.combine(self.appointment_date, self.appointment_time))

    @property
    def token(self):
        return f"CP-{self.pk:06d}"

    @property
    def queue_state(self):
        if self.status != self.Status.BOOKED:
            return self.get_status_display()
        if self.consultation_started_at:
            return "In consultation"
        if self.checked_in_at:
            return "Checked in"
        return "Awaiting check-in"

    @property
    def jitsi_link(self):
        return f"{settings.JITSI_URL}/CarePulse-{self.room_key}" if self.room_key else ""

    def __str__(self):
        return f"{self.patient} · {self.appointment_date} {self.appointment_time:%H:%M}"


class QueueEvent(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE, related_name="queue_events")
    actor = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    event = models.CharField(max_length=16, choices=[
        ("check_in", "Checked in"), ("undo_check_in", "Check-in undone"),
        ("no_show", "Marked missed"), ("restore", "Restored"),
    ])
    occurred_at = models.DateTimeField(auto_now_add=True)


def payment_reference():
    return secrets.token_hex(16)


class PaymentAttempt(models.Model):
    class State(models.TextChoices):
        OPEN = "open", "Awaiting payment"
        EXPIRED = "expired", "Checkout expired"
        PAID = "paid", "Paid"
        REFUND_PENDING = "refund_pending", "Refund pending"
        REFUNDED = "refunded", "Refunded"

    reference = models.CharField(max_length=32, unique=True, default=payment_reference, editable=False)
    patient = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    doctor = models.ForeignKey(Doctor, null=True, on_delete=models.SET_NULL)
    visit_date = models.DateField()
    visit_time = models.TimeField()
    visit_type = models.CharField(max_length=6, choices=Appointment.VisitType)
    reason = models.CharField(max_length=255, blank=True)
    amount_minor = models.PositiveIntegerField()
    state = models.CharField(max_length=16, choices=State, default=State.OPEN)
    expires_at = models.DateTimeField()
    released_at = models.DateTimeField(null=True, blank=True)
    session_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    intent_id = models.CharField(max_length=255, null=True, blank=True, unique=True)
    refund_id = models.CharField(max_length=255, blank=True, db_index=True)
    failed_at = models.DateTimeField(null=True, blank=True)
    refund_failed_at = models.DateTimeField(null=True, blank=True)
    appointment = models.OneToOneField(Appointment, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="payment_attempt")
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def amount(self):
        return Decimal(self.amount_minor) / 100

    class Meta:
        indexes = [
            models.Index(fields=["doctor", "visit_date", "visit_time", "state", "expires_at"]),
            models.Index(fields=["patient", "visit_date", "visit_time", "state", "expires_at"]),
        ]


class EmailLog(models.Model):
    appointment = models.ForeignKey(Appointment, on_delete=models.CASCADE)
    event = models.CharField(max_length=24, choices=[
        ("confirmation", "Confirmation"), ("reschedule", "Reschedule"),
        ("cancellation", "Cancellation"), ("review", "Review invitation"), ("reminder", "Reminder"),
    ])
    status = models.CharField(max_length=10, default="pending", choices=[
        ("pending", "Pending"), ("sending", "Sending"), ("sent", "Sent"),
        ("failed", "Failed"), ("skipped", "Skipped"),
    ])
    detail = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class Question(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting approval"
        APPROVED = "approved", "Published"
        REJECTED = "rejected", "Rejected"

    specialty = models.ForeignKey(Specialty, on_delete=models.PROTECT)
    title = models.CharField(max_length=150)
    details = models.TextField(max_length=3000)
    age = models.PositiveSmallIntegerField(validators=[MaxValueValidator(120)])
    gender = models.CharField(max_length=24)
    notification_email = models.EmailField(max_length=150, blank=True)
    owner = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)
    owner_guest_hash = models.CharField(max_length=64, blank=True, db_index=True)
    status = models.CharField(max_length=8, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)


class Answer(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="answers")
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="answers")
    answer = models.TextField(max_length=3000)
    offer = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)


class FollowUp(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="followups")
    message = models.TextField(max_length=3000)
    status = models.CharField(max_length=8, choices=Question.Status, default=Question.Status.APPROVED)
    created_at = models.DateTimeField(auto_now_add=True)


class Review(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Awaiting approval"
        APPROVED = "approved", "Published"
        HIDDEN = "hidden", "Hidden"

    appointment = models.OneToOneField(Appointment, on_delete=models.CASCADE, related_name="review")
    doctor = models.ForeignKey(Doctor, on_delete=models.CASCADE, related_name="reviews")
    patient = models.ForeignKey(User, on_delete=models.CASCADE)
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
    title = models.CharField(max_length=150)
    comment = models.TextField(max_length=2400)
    status = models.CharField(max_length=8, choices=Status, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(condition=Q(rating__range=(1, 5)), name="review_rating_range")]
