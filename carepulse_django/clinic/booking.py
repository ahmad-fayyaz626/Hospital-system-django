import secrets
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from math import ceil, floor

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .mail import queue_visit_email
from .models import Appointment, Doctor, PaymentAttempt, QueueEvent


def slot_datetime(day, start):
    return timezone.make_aware(datetime.combine(day, start))


def scheduled_times(doctor, day):
    override = doctor.date_schedules.filter(schedule_date=day).first()
    if override:
        return [time.fromisoformat(start) for start in override.slot_times]
    return list(doctor.weekly_slots.filter(weekday=day.weekday()).values_list("slot_time", flat=True))


def payment_holds():
    return PaymentAttempt.objects.filter(state="open", expires_at__gt=timezone.now())


def available_times(doctor, day, patient=None, exclude_visit=None, exclude_attempt=None):
    """List published starts after filtering conflicts and unexpired checkout holds."""
    if day < timezone.localdate():
        return []
    visits = Appointment.objects.filter(appointment_date=day, status__in=["booked", "completed"])
    holds = payment_holds().filter(visit_date=day)
    owners = Q(doctor=doctor)
    if patient:
        owners |= Q(patient=patient)
    reserved = set(visits.filter(owners).exclude(pk=exclude_visit).values_list("appointment_time", flat=True))
    reserved.update(holds.filter(owners).exclude(pk=exclude_attempt).values_list("visit_time", flat=True))
    now = timezone.now()
    return [start for start in scheduled_times(doctor, day) if start not in reserved and slot_datetime(day, start) > now]


def next_available_day(doctor, after, patient=None):
    """Find the next published opening using one range query per scheduling table."""
    days = min(90, (date.max - after).days)
    if not days:
        return None
    end = after + timedelta(days=days)
    weekly = defaultdict(set)
    for weekday, start in doctor.weekly_slots.values_list("weekday", "slot_time"):
        weekly[weekday].add(start)
    overrides = {
        day: {time.fromisoformat(start) for start in starts}
        for day, starts in doctor.date_schedules.filter(schedule_date__gt=after, schedule_date__lte=end)
        .values_list("schedule_date", "slot_times")
    }
    if not weekly and not overrides:
        return None
    reserved = defaultdict(set)
    owners = Q(doctor=doctor)
    if patient:
        owners |= Q(patient=patient)
    bookings = Appointment.objects.filter(owners,
        appointment_date__gt=after, appointment_date__lte=end, status__in=["booked", "completed"],
    ).values_list("appointment_date", "appointment_time")
    holds = payment_holds().filter(owners, visit_date__gt=after, visit_date__lte=end).values_list("visit_date", "visit_time")
    for day, start in [*bookings, *holds]:
        reserved[day].add(start)
    for offset in range(1, days + 1):
        day = after + timedelta(days=offset)
        if overrides.get(day, weekly[day.weekday()]) - reserved[day]:
            return day
    return None


@transaction.atomic
def create_booking(*, patient, doctor, day, start, reason, actor, visit_type="clinic",
                   source="online", previous=None, attempt=None, hold=False):
    """Recheck the slot under SQLite's write lock, then save a visit or a checkout hold."""
    if not doctor or not patient or patient.role != "patient":
        raise ValidationError("Select an available doctor and patient.")
    # The form may have loaded the doctor before a concurrent fee or profile update.
    try:
        doctor.refresh_from_db()
    except Doctor.DoesNotExist as exc:
        raise ValidationError("This doctor is no longer available.") from exc
    if not doctor.user.is_active or not patient.is_active:
        raise ValidationError("Select an active doctor and patient.")
    if previous:
        try:
            previous.refresh_from_db()
        except Appointment.DoesNotExist as exc:
            raise ValidationError("This appointment is no longer awaiting rebooking.") from exc
        if (previous.patient_id != patient.pk or previous.status != "cancelled"
                or previous.cancellation_reason not in {"doctor", "leave", "hours"}
                or previous.patient_deleted or hasattr(previous, "replacement")):
            raise ValidationError("This appointment is no longer awaiting rebooking.")
        reason, visit_type = previous.reason, previous.consultation_type

    if start not in available_times(doctor, day, patient, exclude_attempt=attempt.pk if attempt else None):
        raise ValidationError("That start is no longer available. Choose another time.")

    fee = doctor.video_fee if visit_type == "video" else doctor.fee
    if visit_type == "video" and not doctor.accepts_video_bookings:
        raise ValidationError("This doctor does not offer video visits.")
    if hold:
        if fee is None or fee <= 0:
            raise ValidationError("Online payment is unavailable for this visit type.")
        return PaymentAttempt.objects.create(
            patient=patient, doctor=doctor, visit_date=day, visit_time=start, visit_type=visit_type,
            reason=reason, amount_minor=int(fee * 100), expires_at=timezone.now() + timedelta(minutes=35),
        )

    payment = Appointment.Payment.CLINIC_DUE
    if attempt:
        payment, fee = Appointment.Payment.ONLINE_PAID, Decimal(attempt.amount_minor) / 100
    elif previous and previous.payment_state in {"online_paid", "clinic_paid"}:
        payment, fee = previous.payment_state, previous.booked_fee
    if visit_type == "video" and payment != Appointment.Payment.ONLINE_PAID:
        raise ValidationError("Video consultations require payment online.")

    walk_in = source == "walk_in"
    if walk_in and day != timezone.localdate():
        raise ValidationError("Walk-in check-in is only available for today.")
    visit = Appointment.objects.create(
        patient=patient, doctor=doctor, appointment_date=day, appointment_time=start,
        reason=reason, consultation_type=visit_type, booked_by=actor, booking_source=source,
        booked_fee=fee, payment_state=payment, previous_appointment=previous,
        checked_in_at=timezone.now() if walk_in else None, checked_in_by=actor if walk_in else None,
        room_key=secrets.token_hex(24) if visit_type == "video" else None,
        collected_by=previous.collected_by if previous and payment == "clinic_paid" else None,
        collected_at=previous.collected_at if previous and payment == "clinic_paid" else None,
    )
    if attempt:
        attempt.appointment, attempt.state = visit, PaymentAttempt.State.PAID
        attempt.save(update_fields=["appointment", "state"])
    elif previous and payment == "online_paid":
        # The paid reservation moves to its replacement so refunds follow the current visit.
        moved = PaymentAttempt.objects.filter(appointment=previous, state="paid").update(appointment=visit)
        if not moved:
            raise ValidationError("The original payment needs clinic review before rebooking.")
    if walk_in:
        QueueEvent.objects.create(appointment=visit, actor=actor, event="check_in")
    queue_visit_email(visit, "reschedule" if previous else "confirmation")
    return visit


def waiting_queue(doctor):
    return Appointment.objects.filter(
        doctor=doctor, appointment_date=timezone.localdate(), status="booked",
        checked_in_at__isnull=False, consultation_started_at__isnull=True,
    ).select_related("patient").order_by("appointment_time", "checked_in_at", "pk")


def current_consultation(doctor):
    return doctor.appointments.filter(status="booked", consultation_started_at__isnull=False).first()


def estimate_queue_wait(visit):
    """Estimate a checked-in patient's wait without showing other patients' data."""
    if (visit.status != "booked" or not visit.checked_in_at or visit.consultation_started_at
            or visit.appointment_date != timezone.localdate()):
        return None

    now = timezone.now()
    doctor = visit.doctor
    waiting = list(waiting_queue(doctor))
    ahead = next((index for index, row in enumerate(waiting) if row.pk == visit.pk), None)
    if ahead is None:
        return None
    low, high = doctor.queue_min_minutes * 60, doctor.queue_max_minutes * 60
    history = doctor.appointments.filter(
        consultation_finished_at__gte=now - timedelta(days=60),
        consultation_started_at__isnull=False,
    ).order_by("-consultation_finished_at").values_list("consultation_started_at", "consultation_finished_at")
    durations = []
    for started, finished in history.iterator():
        seconds = (finished - started).total_seconds()
        if 120 <= seconds <= 7200:
            durations.append(seconds)
        if len(durations) == 24:
            break
    if len(durations) >= 8:
        durations.sort()
        last = len(durations) - 1
        low, high = durations[floor(last * .25)], durations[ceil(last * .75)]

    current = current_consultation(doctor)
    earliest = latest = now
    if current:
        elapsed = (now - current.consultation_started_at).total_seconds()
        if elapsed >= high:
            return {"ahead": ahead, "delayed": True, "label": "Delayed"}
        earliest += timedelta(seconds=max(0, low - elapsed))
        latest += timedelta(seconds=high - elapsed)
    for preceding in waiting[:ahead]:
        earliest = max(earliest, preceding.starts_at) + timedelta(seconds=low)
        latest = max(latest, preceding.starts_at) + timedelta(seconds=high)
    lower = ceil((max(earliest, visit.starts_at) - now).total_seconds() / 60)
    upper = ceil((max(latest, visit.starts_at) - now).total_seconds() / 60)
    label = "Ready for your doctor" if upper == 0 else f"{lower}–{upper} minutes"
    return {"ahead": ahead, "low": lower, "high": upper, "label": label}
