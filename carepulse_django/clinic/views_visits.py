import logging
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateformat import time_format
from django.utils.cache import add_never_cache_headers
from django.utils.dateparse import parse_date
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .access import allowed_visits, get_visit, roles_required
from .booking import (available_times, create_booking, current_consultation, estimate_queue_wait,
                      payment_holds, waiting_queue)
from .forms import BookingForm, ChangeTimeForm, NotesForm, TokenForm
from .mail import queue_visit_email
from .models import Appointment, Doctor, EmailLog, PaymentAttempt, QueueEvent, User
from .payments import checkout_url, reconcile_session, record_refund, refresh_checkout, stripe_api, try_refund

logger = logging.getLogger(__name__)


def requested_date(value, default=None):
    try:
        return parse_date(value or "") or default
    except ValueError:
        return default


@require_GET
def slots(request):
    """Return current published starts to the booking and front-desk forms."""
    day = requested_date(request.GET.get("date"))
    doctor_id = request.GET.get("doctor", "")
    if not doctor_id.isdecimal() or len(doctor_id) > 18 or not day:
        return JsonResponse({"times": [], "error": "Select a doctor and valid date."}, status=400)
    doctor = get_object_or_404(Doctor, pk=int(doctor_id), user__is_active=True)
    role = request.user.role if request.user.is_authenticated else "guest"
    patient = request.user if role == "patient" else None
    if role in {"admin", "receptionist"}:
        patient_id = request.GET.get("patient", "")
        if patient_id.isdecimal() and len(patient_id) <= 18:
            patient = User.objects.filter(pk=int(patient_id), role="patient").first()
    times = {start.strftime("%H:%M"): time_format(start, "g:i A") for start in available_times(doctor, day, patient)}
    response = JsonResponse({"times": list(times), "time_labels": times,
                             "on_leave": doctor.date_schedules.filter(schedule_date=day, slot_times=[]).exists(),
                             "clinic_fee": str(doctor.fee),
                             "video_fee": str(doctor.video_fee) if doctor.accepts_video_bookings else None})
    add_never_cache_headers(response)
    return response


@roles_required("patient")
def book_appointment(request):
    """Display the booking form, validate the selection, then save or open Stripe."""
    submitted = request.method == "POST"
    selection = request.POST if submitted else request.GET
    doctor_id = selection.get("doctor", "")
    doctor = Doctor.objects.filter(user__is_active=True, pk=int(doctor_id)).first() if doctor_id.isdecimal() and len(doctor_id) <= 18 else None
    day = requested_date(selection.get("appointment_date" if submitted else "date"), timezone.localdate())
    visit_type = "video" if (
        selection.get("type") == "video" and settings.STRIPE_ENABLED and doctor and doctor.accepts_video_bookings
    ) else "clinic"
    initial = {"doctor": doctor, "appointment_date": day, "appointment_time": selection.get("time"),
               "consultation_type": visit_type, "payment_method": "online" if visit_type == "video" else "clinic"}
    times = available_times(doctor, day, request.user) if doctor else []
    form = BookingForm(request.POST if submitted else None, initial=initial, times=times, online=settings.STRIPE_ENABLED)

    if submitted and "load_times" not in request.POST and form.is_valid():
        data = form.cleaned_data
        online = data["payment_method"] == "online"
        try:
            saved = create_booking(patient=request.user, doctor=data["doctor"], day=data["appointment_date"],
                                   start=data["appointment_time"], reason=data["reason"], actor=request.user,
                                   visit_type=data["consultation_type"], hold=online)
        except (ValidationError, IntegrityError) as error:
            form.add_error("appointment_time", str(error.message) if isinstance(error, ValidationError)
                           else "That start has already been taken.")
        else:
            if online:
                try:
                    return redirect(checkout_url(saved))
                except Exception as error:
                    logger.warning("Checkout could not open for payment %s (%s)", saved.pk, type(error).__name__)
                    return redirect(reverse("payment_status", args=[saved.reference]) + "?checkout=unavailable")
            messages.success(request, "Appointment confirmed. Your check-in token is on the slip.")
            return redirect("appointment_slip", saved.pk)

    return render(request, "clinic/booking.html", {
        "title": "Schedule your consultation", "form": form, "doctor": doctor, "online": settings.STRIPE_ENABLED,
        "today": timezone.localdate(), "desk": False, "initial_video": visit_type == "video",
        "on_leave": doctor and doctor.date_schedules.filter(schedule_date=day, slot_times=[]).exists(),
    })


@roles_required("patient")
def patient_dashboard(request):
    """Show the patient's visible visits, archived history, and open checkouts."""
    selected = request.GET.get("status", "")
    archived = request.GET.get("view") == "archive" or selected == "archived"
    visits = allowed_visits(request.user).filter(patient_archived=archived)
    if selected in Appointment.Status.values and not archived:
        visits = visits.filter(status=selected)
    page = Paginator(visits, 20).get_page(request.GET.get("page"))
    for visit in page:
        visit.wait = estimate_queue_wait(visit)
    return render(request, "clinic/patient_dashboard.html", {
        "visits": page.object_list, "page": page, "archived": archived, "selected_status": selected,
        "statuses": Appointment.Status.choices,
        "payments": PaymentAttempt.objects.select_related("doctor__user", "appointment__doctor__user").filter(patient=request.user).filter(
            Q(state="open", expires_at__gt=timezone.now()) | Q(state__in=["refund_pending", "refunded"])
        ).order_by("-id")[:20],
    })


@login_required
def appointment_slip(request, pk):
    """Open a printable visit slip for its patient, assigned doctor, or desk staff."""
    visit = get_visit(request.user, pk)
    join = (visit.status == "booked" and visit.payment_state == "online_paid" and visit.jitsi_link
            and request.user.role in {"patient", "doctor", "admin"})
    email_log = None
    if request.user.role == "patient":
        email_log = EmailLog.objects.filter(
            appointment=visit, event__in=["confirmation", "reschedule", "cancellation"],
        ).first()
    return render(request, "clinic/slip.html", {
        "visit": visit, "wait": estimate_queue_wait(visit), "join_url": visit.jitsi_link if join else None,
        "today": timezone.localdate(), "email_log": email_log,
    })


@roles_required("patient", "doctor", "admin")
@require_POST
def cancel_appointment(request, pk):
    """Cancel an unstarted visit and persist qualifying patient refunds before calling Stripe."""
    role = request.user.role
    with transaction.atomic():
        visit = get_visit(request.user, pk)
        if visit.status == "cancelled":
            messages.info(request, "This appointment was already cancelled.")
        elif visit.status != "booked" or visit.consultation_started_at:
            messages.error(request, "Only a booked, unstarted appointment can be cancelled.")
        elif role == "patient" and visit.appointment_date < timezone.localdate():
            messages.error(request, "Contact the clinic about a past appointment.")
        else:
            visit.status = "cancelled"
            visit.cancellation_reason = {"patient": "patient", "doctor": "doctor", "admin": "staff"}[role]
            if (role == "patient" and visit.payment_state == "online_paid"
                    and visit.starts_at - timezone.now() >= timedelta(hours=2)):
                payment = PaymentAttempt.objects.filter(appointment=visit, state="paid", intent_id__isnull=False).first()
                if not payment:
                    messages.error(request, "The payment record needs clinic review before this visit can be cancelled.")
                    return redirect("appointment_slip", pk)
                payment.state = "refund_pending"
                payment.save(update_fields=["state"])
                visit.payment_state = "refund_pending"
                transaction.on_commit(lambda: try_refund(payment.pk), robust=True)
            visit.save(update_fields=["status", "cancellation_reason", "payment_state"])
            queue_visit_email(visit, "cancellation")
            messages.success(request, "Appointment cancelled. The time slot has been released.")
    return redirect("appointment_slip", pk)


@roles_required("patient", "admin")
@require_POST
def appointment_history(request, pk):
    """Archive or remove patient history and allow administrators to remove eligible records."""
    action = request.POST.get("action")
    with transaction.atomic():
        visit = get_visit(request.user, pk)
        if request.user.role == "patient":
            if action in {"archive", "restore"}:
                visit.patient_archived = action == "archive"
                visit.save(update_fields=["patient_archived"])
            elif action == "delete" and visit.status != "booked":
                visit.patient_deleted = True
                visit.save(update_fields=["patient_deleted"])
            else:
                messages.error(request, "A booked visit cannot be removed. Open its slip to see available actions.")
            return redirect("patient_dashboard")
        if action == "delete" and visit.status in {"cancelled", "no_show"}:
            if visit.payment_state != "clinic_due":
                messages.error(request, "Keep this visit as a payment record.")
            else:
                visit.delete()
                messages.success(request, "Appointment removed.")
        else:
            messages.error(request, "Only cancelled or missed visits without a payment can be deleted.")
    return redirect("operations")


@roles_required("doctor", "admin")
def reschedule_visit(request, pk):
    """Move an unstarted staff-authorized appointment to an open published slot."""
    visit = get_visit(request.user, pk)
    form = ChangeTimeForm(request.POST if request.method == "POST" else None,
                          initial={"appointment_date": visit.appointment_date, "appointment_time": visit.appointment_time})
    if request.method == "POST" and form.is_valid():
        day, start = form.cleaned_data.values()
        with transaction.atomic():
            visit.refresh_from_db()
            if visit.status != "booked" or visit.checked_in_at or visit.consultation_started_at:
                form.add_error(None, "Only booked visits awaiting check-in can be moved.")
            elif start not in available_times(visit.doctor, day, visit.patient, exclude_visit=visit.pk):
                form.add_error("appointment_time", "Choose an upcoming, unoccupied published start.")
            else:
                if (visit.appointment_date, visit.appointment_time) != (day, start):
                    visit.appointment_date, visit.appointment_time = day, start
                    visit.save(update_fields=["appointment_date", "appointment_time"])
                    queue_visit_email(visit, "reschedule")
                messages.success(request, "Appointment time updated.")
                return redirect("appointment_slip", pk)
    return render(request, "clinic/form_page.html", {"title": "Reschedule appointment", "form": form, "submit": "Save time"})


@roles_required("admin", "receptionist")
@require_POST
def check_in(request):
    """Validate an appointment token and record today's arrival exactly once."""
    form = TokenForm(request.POST)
    if form.is_valid():
        token = form.cleaned_data["token"]
        with transaction.atomic():
            visit = Appointment.objects.filter(pk=int(token.split("-")[1])).first()
            today = timezone.localdate()
            if not visit or visit.token != token:
                messages.error(request, "No appointment matches that token. Check the number on the appointment slip.")
            elif visit.status == "no_show" and visit.appointment_date == today:
                messages.warning(request, "This appointment was marked missed. Restore it in Attendance review before checking in.")
            elif visit.status != "booked":
                messages.warning(request, f"This appointment is {visit.get_status_display().lower()} and cannot be checked in.")
            elif visit.appointment_date > today:
                day_label = visit.appointment_date.strftime("%A, %d %B %Y")
                start = time_format(visit.appointment_time, "g:i A")
                messages.info(request, f"Booking found for {day_label} at {start}. Check-in opens on the appointment date.")
            elif visit.appointment_date < today:
                messages.warning(request, "This appointment date has passed. Contact the clinic to arrange a new visit.")
            elif visit.checked_in_at:
                messages.info(request, "This patient is already checked in.")
            else:
                visit.checked_in_at, visit.checked_in_by = timezone.now(), request.user
                visit.save(update_fields=["checked_in_at", "checked_in_by"])
                QueueEvent.objects.create(appointment=visit, actor=request.user, event="check_in")
                messages.success(request, "Patient checked in.")
    else:
        messages.error(request, form.errors["token"][0])
    return redirect("reception")


@roles_required("patient")
@require_POST
def video_check_in(request, pk):
    """Let the owner enter the queue for today's paid video appointment."""
    with transaction.atomic():
        visit = get_visit(request.user, pk)
        if (visit.status != "booked" or visit.appointment_date != timezone.localdate()
                or visit.consultation_type != "video" or visit.payment_state != "online_paid"):
            messages.error(request, "Video check-in opens on the day of a paid video visit.")
        elif not visit.checked_in_at:
            visit.checked_in_at, visit.checked_in_by = timezone.now(), request.user
            visit.save(update_fields=["checked_in_at", "checked_in_by"])
            QueueEvent.objects.create(appointment=visit, actor=request.user, event="check_in")
            messages.success(request, "You are checked in. Your video room is available.")
    return redirect("appointment_slip", pk)


@roles_required("admin", "receptionist")
@require_POST
def correct_attendance(request, pk):
    """Undo, mark missed, or restore today's visit using the latest audit record."""
    action = request.POST.get("action")
    with transaction.atomic():
        visit = get_visit(request.user, pk)
        latest = visit.queue_events.order_by("-pk").values_list("pk", flat=True).first() or 0
        if str(latest) != request.POST.get("version"):
            messages.error(request, "The queue has changed. Review the appointment and try again.")
            return redirect("reception")
        if visit.appointment_date != timezone.localdate() or visit.consultation_started_at:
            messages.error(request, "Only today's unstarted visits can have their attendance corrected.")
            return redirect("reception")
        if action == "undo_check_in" and visit.status == "booked" and visit.checked_in_at:
            visit.checked_in_at = visit.checked_in_by = None
        elif (action == "no_show" and visit.status == "booked" and not visit.checked_in_at
              and timezone.now() >= visit.starts_at + timedelta(minutes=15)):
            visit.status = "no_show"
        elif action == "restore" and visit.status == "no_show" and not visit.patient_deleted:
            owners = Q(doctor=visit.doctor) | Q(patient=visit.patient)
            occupied = Appointment.objects.filter(
                owners, appointment_date=visit.appointment_date, appointment_time=visit.appointment_time,
                status__in=["booked", "completed"],
            ).exists()
            held = payment_holds().filter(owners, visit_date=visit.appointment_date, visit_time=visit.appointment_time).exists()
            override = visit.doctor.date_schedules.filter(schedule_date=visit.appointment_date).first()
            if occupied or held or (override and visit.appointment_time.strftime("%H:%M") not in override.slot_times):
                messages.error(request, "This visit conflicts with the current schedule or a reservation.")
                return redirect("reception")
            visit.status, visit.removed_from_caseload = "booked", False
        else:
            messages.error(request, "That attendance change is unavailable. Mark missed visits after 15 minutes.")
            return redirect("reception")
        visit.save(update_fields=["status", "checked_in_at", "checked_in_by", "removed_from_caseload"])
        QueueEvent.objects.create(appointment=visit, actor=request.user, event=action)
        messages.success(request, "Attendance updated.")
    return redirect("reception")


@roles_required("admin", "receptionist")
@require_POST
def collect_fee(request, pk):
    """Record a clinic payment once and attribute it to the front-desk account."""
    try:
        amount = Decimal(request.POST.get("amount", ""))
    except InvalidOperation:
        amount = None
    changed = amount is not None and amount.is_finite() and Appointment.objects.filter(
        pk=pk, status__in=["booked", "completed"], booked_fee=amount,
        consultation_type="clinic", payment_state="clinic_due",
    ).update(payment_state="clinic_paid", collected_by=request.user, collected_at=timezone.now())
    if changed:
        messages.success(request, "Clinic payment recorded.")
    else:
        messages.error(request, "This appointment has no in-clinic balance to collect.")
    return redirect("reception")


@roles_required("doctor")
def doctor_dashboard(request):
    """Show the assigned doctor's queue, current consultation, and schedule history."""
    doctor = get_object_or_404(Doctor, user=request.user)
    current = current_consultation(doctor)
    waiting = waiting_queue(doctor)
    next_visit = waiting.first()
    visits = allowed_visits(request.user)
    status = request.GET.get("status", "")
    kind = request.GET.get("type", "")
    query = request.GET.get("q", "").strip()[:100]
    patient_id = request.GET.get("patient", "")
    if patient_id.isdecimal() and len(patient_id) <= 18:
        visits = visits.filter(patient_id=int(patient_id))
    if status in Appointment.Status.values:
        visits = visits.filter(status=status)
    elif status == "today":
        visits = visits.filter(appointment_date=timezone.localdate(), status="booked")
    if status in {"booked", "today"}:
        visits = visits.order_by("appointment_date", "appointment_time", "pk")
    if kind in Appointment.VisitType.values:
        visits = visits.filter(consultation_type=kind)
    if query:
        visits = visits.filter(patient__full_name__icontains=query)
    page = Paginator(visits, 20).get_page(request.GET.get("page"))
    return render(request, "clinic/doctor_dashboard.html", {
        "doctor": doctor, "current": current, "waiting": waiting,
        "can_start": bool(next_visit and not current),
        "seen": doctor.appointments.filter(consultation_finished_at__date=timezone.localdate()).count(),
        "visits": page.object_list, "page": page, "selected_patient": patient_id, "selected_status": status,
        "selected_kind": kind, "q": query, "statuses": Appointment.Status.choices,
    })


@roles_required("doctor")
@require_POST
def start_consultation(request, pk):
    """Start the first checked-in visit when no consultation is in progress."""
    with transaction.atomic():
        visit = get_visit(request.user, pk)
        current = current_consultation(visit.doctor)
        next_visit = waiting_queue(visit.doctor).first()
        if current and current.pk == pk:
            messages.info(request, "This consultation is already in progress.")
        elif current or not next_visit or next_visit.pk != pk:
            messages.error(request, "Start the first checked-in visit after the current consultation finishes.")
        else:
            visit.consultation_started_at = timezone.now()
            visit.save(update_fields=["consultation_started_at"])
            messages.success(request, "Consultation started.")
    return redirect("doctor_dashboard")


@roles_required("doctor", "admin")
def complete_consultation(request, pk):
    """Complete an active visit, with notes supplied by the assigned doctor."""
    visit = get_visit(request.user, pk)
    form = NotesForm(request.POST if request.method == "POST" else None, initial={"notes": visit.doctor_notes})
    destination = "doctor_dashboard" if request.user.role == "doctor" else "operations"
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            visit.refresh_from_db()
            if visit.status == "completed":
                return redirect(destination)
            if visit.status == "booked" and visit.consultation_started_at:
                visit.status, visit.consultation_finished_at = "completed", timezone.now()
                if request.user.role == "doctor":
                    visit.doctor_notes = form.cleaned_data["notes"]
                visit.save(update_fields=["status", "consultation_finished_at", "doctor_notes"])
                queue_visit_email(visit, "review")
                messages.success(request, "Consultation completed and notes saved.")
                return redirect(destination)
            form.add_error(None, "Start the consultation from your live queue first.")
    elif request.method != "POST" and (visit.status != "booked" or not visit.consultation_started_at):
        messages.error(request, "Open the consultation currently in progress.")
        return redirect(destination)
    return render(request, "clinic/form_page.html", {
        "title": f"Complete consultation with {visit.patient}", "form": form,
        "submit": "Complete consultation", "description": "The patient can read these notes from their appointment slip.",
    })


@login_required
@require_GET
def queue_status(request):
    """Return only role-authorized queue states and patient wait estimates."""
    visits = allowed_visits(request.user).filter(
        Q(appointment_date=timezone.localdate()) | Q(consultation_finished_at__date=timezone.localdate())
        | Q(status="booked", consultation_started_at__isnull=False)
    )
    payload = {
        str(visit.pk): {"state": visit.queue_state, "status": visit.status,
                        "payment": visit.get_payment_state_display(), "payment_state": visit.payment_state,
                        "wait": estimate_queue_wait(visit)}
        for visit in visits
    }
    response = JsonResponse({"visits": payload})
    add_never_cache_headers(response)
    return response


@roles_required("patient")
def payment_status(request, reference):
    """Show provider-verified payment state and let the patient recover an interrupted checkout."""
    attempt = get_object_or_404(PaymentAttempt, reference=reference, patient=request.user)
    action = request.POST.get("action") if request.method == "POST" else None
    checkout_return = request.GET.get("checkout") == "success" or "returned" in request.GET
    needs_verification = bool(checkout_return and attempt.session_id and attempt.state == "open")
    checkout_error = request.GET.get("checkout") == "unavailable"
    error_notice = ""
    booking_url = reverse("book_appointment")
    if attempt.doctor_id:
        booking_url += f"?doctor={attempt.doctor_id}&date={attempt.visit_date.isoformat()}&type={attempt.visit_type}"
    if action:
        try:
            if action == "checkout":
                return redirect(checkout_url(attempt))
            if action in {"refresh", "cancel", "restart"}:
                refresh_checkout(attempt, cancel=action != "refresh")
        except ValidationError as exc:
            error_notice = exc.message
        except Exception as exc:
            logger.warning("Stripe request failed for payment %s (%s)", attempt.pk, type(exc).__name__)
            error_notice = "Stripe could not be reached. Try again in a moment."
        attempt.refresh_from_db()
        if action == "restart" and attempt.state == "expired":
            return redirect(booking_url)
        checkout_error |= action == "checkout" and bool(error_notice)

    remaining = attempt.expires_at - timezone.now()
    can_continue = (settings.STRIPE_ENABLED and attempt.state == "open" and remaining > timedelta()
                    and (attempt.session_id or remaining >= timedelta(minutes=30)))
    state = attempt.state
    if state == "open":
        if needs_verification and not action:
            state = "verifying"
        elif remaining <= timedelta():
            state = "expired"
        elif attempt.failed_at:
            state = "declined"
        elif checkout_error or not can_continue:
            state = "unavailable"
        elif checkout_return and request.GET.get("checkout") == "success":
            state = "pending"
    if state == "paid":
        if not attempt.appointment_id:
            state = "paid_without_visit"
        elif attempt.appointment.status == "cancelled":
            state = "paid_cancelled"
    if state == "expired" and attempt.failed_at and not attempt.released_at:
        state = "declined"
    confirmation_email = None
    if state == "paid":
        confirmation_email = EmailLog.objects.filter(appointment_id=attempt.appointment_id, event__in=["confirmation", "reschedule"]).first()
    response = render(request, "clinic/payment_status.html", {
        "attempt": attempt, "state": state, "auto_verify": state == "verifying",
        "can_continue": can_continue, "booking_url": booking_url, "error_notice": error_notice,
        "amount": attempt.amount,
        "confirmation_email": confirmation_email,
        "stripe_test_mode": settings.STRIPE_SECRET_KEY.startswith(("sk_test_", "rk_test_")),
    })
    add_never_cache_headers(response)
    return response


@csrf_exempt
@require_POST
def stripe_webhook(request):
    """Authenticate Stripe's event and apply its idempotent checkout or refund transition."""
    if not settings.STRIPE_ENABLED:
        return HttpResponse(status=503)
    try:
        stripe = stripe_api()
    except ValidationError:
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(request.body, request.headers.get("Stripe-Signature", ""),
                                                settings.STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError):
        return HttpResponse(status=400)
    kind, obj = event["type"], event["data"]["object"].to_dict()
    try:
        if kind in {"checkout.session.completed", "checkout.session.expired", "checkout.session.async_payment_succeeded"}:
            reconcile_session(obj)
        elif kind == "checkout.session.async_payment_failed":
            PaymentAttempt.objects.filter(reference=(obj.get("metadata") or {}).get("carepulse_checkout"),
                                          session_id=obj["id"], state="open").update(
                                              state="expired", failed_at=timezone.now())
        elif kind == "payment_intent.payment_failed":
            PaymentAttempt.objects.filter(reference=(obj.get("metadata") or {}).get("carepulse_checkout"),
                                          state="open").update(failed_at=timezone.now())
        elif kind in {"refund.created", "refund.updated", "refund.failed"}:
            record_refund(obj)
    except ValidationError:
        return HttpResponse(status=400)
    except Exception:
        logger.exception("A verified Stripe event could not be processed")
        return HttpResponse(status=503)
    return HttpResponse(status=200)
