import hashlib

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Exists, OuterRef, ProtectedError, Q, Subquery
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .access import allowed_visits, roles_required
from .booking import available_times, create_booking, current_consultation, payment_holds, waiting_queue
from .forms import (AccountForm, DateScheduleForm, DeskBookingForm, DoctorForm, PhonePatientForm,
                    ProfileForm, SpecialtyForm, TimingForm, TokenForm, WeeklyForm)
from .mail import deliver_visit_email, queue_visit_email
from .models import Appointment, DateSchedule, Doctor, EmailLog, QueueEvent, Specialty, User, WeeklySlot
from .photos import delete_photo, upload_photo
from .views_visits import requested_date


@roles_required("admin", "receptionist")
def reception(request, previous_pk=None):
    """Search or register patients, book calls/walk-ins/replacements, and monitor attendance."""
    today = timezone.localdate()
    previous = None
    if previous_pk:
        previous = get_object_or_404(
            allowed_visits(request.user), pk=previous_pk, status="cancelled",
            cancellation_reason__in=["leave", "hours", "doctor"], patient_deleted=False, replacement__isnull=True,
        )
    mode = "rebooking" if previous else ("walk_in" if request.GET.get("mode") == "walk_in" else "phone")
    action = request.POST.get("action") if request.method == "POST" else None
    search = request.GET.get("q", "").strip()[:100]
    patients = User.objects.filter(role="patient")
    phone_form = PhonePatientForm(request.POST if action == "register" else None)
    if action == "register" and not previous and phone_form.is_valid():
        patient = phone_form.save(commit=False)
        patient.set_unusable_password()
        patient.save()
        messages.success(request, "Phone-only patient record created.")
        return redirect(f"{reverse('reception')}?mode={mode}&patient={patient.pk}")
    data = request.POST if action == "book" else request.GET
    selected_id = data.get("patient", "")
    selected = previous.patient if previous else (
        patients.filter(pk=int(selected_id)).first() if selected_id.isdecimal() and len(selected_id) <= 18 else None
    )
    matches = patients.none()
    if search and not previous:
        matches = patients.filter(Q(full_name__icontains=search) | Q(email__icontains=search)
                                  | Q(phone__icontains=search)).order_by("full_name")[:20]
    patient_options = patients.filter(pk=selected.pk) if selected else patients.none()
    doctor_id = data.get("doctor", "")
    doctor = Doctor.objects.filter(user__is_active=True, pk=int(doctor_id)).first() if doctor_id.isdecimal() and len(doctor_id) <= 18 else None
    if not doctor and previous and not doctor_id:
        doctor = previous.doctor
    day = requested_date(data.get("appointment_date"), today) if mode != "walk_in" else today
    times = available_times(doctor, day, selected) if doctor else []
    booking_data = request.POST.copy() if action == "book" else None
    if booking_data is not None and previous:
        booking_data["patient"] = previous.patient_id
    if booking_data is not None and mode == "walk_in":
        booking_data["appointment_date"] = today.isoformat()
    form = DeskBookingForm(booking_data, times=times, patients=patient_options, initial={
        "patient": selected, "appointment_date": day, "doctor": doctor, "reason": previous.reason if previous else "",
    })
    if action == "book" and "load_times" not in request.POST and form.is_valid():
        booking = form.cleaned_data
        try:
            visit = create_booking(patient=booking["patient"], doctor=booking["doctor"], day=booking["appointment_date"],
                                   start=booking["appointment_time"], reason=booking["reason"], actor=request.user,
                                   source=mode, previous=previous)
        except (ValidationError, IntegrityError) as error:
            form.add_error("appointment_time", error.message if isinstance(error, ValidationError)
                           else "That start or replacement has already been taken.")
        else:
            messages.success(request, "Walk-in booked and checked in." if mode == "walk_in" else "Appointment booked.")
            return redirect("appointment_slip", visit.pk)

    today_visits = allowed_visits(request.user).filter(appointment_date=today, status__in=["booked", "no_show"])
    last_event = QueueEvent.objects.filter(appointment=OuterRef("pk")).order_by("-pk").values("pk")[:1]
    attendance = today_visits.annotate(last_event=Subquery(last_event)).order_by("appointment_time", "pk")
    rebooking = allowed_visits(request.user).filter(
        status="cancelled", appointment_date__gte=today, patient_deleted=False, replacement__isnull=True,
        cancellation_reason__in=["leave", "hours", "doctor"],
    )
    queues = []
    cash_token = request.GET.get("cash_token", "").strip().upper()
    cash_form = TokenForm({"token": cash_token}) if cash_token else TokenForm()
    cash_visit = None
    if cash_token and cash_form.is_valid():
        cash_visit = allowed_visits(request.user).filter(pk=int(cash_token.split("-")[1])).first()
        if cash_visit and cash_visit.token != cash_token:
            cash_visit = None
    seen_today = Appointment.objects.filter(consultation_finished_at__date=today).count()
    for clinician in Doctor.objects.select_related("user", "specialty"):
        waiting = list(waiting_queue(clinician))
        current = current_consultation(clinician)
        if waiting or current:
            queues.append((clinician, waiting, current))
    return render(request, "clinic/reception.html", {
        "mode": mode, "previous": previous, "selected": selected, "q": search, "matches": matches,
        "phone_form": phone_form, "form": form, "today": today, "token_form": TokenForm(),
        "attendance": attendance, "rebooking": rebooking, "queues": queues,
        "waiting_count": sum(len(waiting) for _, waiting, _ in queues), "seen_today": seen_today,
        "current_count": sum(bool(current) for _, _, current in queues),
        "cash_form": cash_form, "cash_visit": cash_visit, "cash_token": cash_token,
        "collections": allowed_visits(request.user).filter(
            appointment_date=today, consultation_type="clinic", payment_state="clinic_due", status__in=["booked", "completed"]
        ),
    })


def schedule_version(value):
    return hashlib.sha256(repr(value).encode()).hexdigest()


@roles_required("doctor", "admin")
def doctor_schedule(request, pk=None):
    """Edit recurring hours or one date and send displaced bookings to reception."""
    doctors = Doctor.objects.select_related("user", "specialty")
    doctor = get_object_or_404(doctors, user=request.user) if request.user.role == "doctor" else get_object_or_404(doctors, pk=pk)
    if pk is not None and pk != doctor.pk:
        return render(request, "403.html", status=403)
    action = request.POST.get("action") if request.method == "POST" else None
    day_input = request.POST.get("day") if action == "date" else request.GET.get("day")
    today = timezone.localdate()
    day = requested_date(day_input, today)
    week = list(doctor.weekly_slots.values_list("weekday", "slot_time"))
    weekly_starts = {str(i): [start.strftime("%H:%M") for weekday, start in week if weekday == i] for i in range(7)}
    initial = {key: ", ".join(starts) for key, starts in weekly_starts.items()}
    initial["version"] = schedule_version(week)
    weekly = WeeklyForm(request.POST if action == "weekly" else None, initial=initial)
    override = doctor.date_schedules.filter(schedule_date=day).first()
    times = override.slot_times if override else None
    date_mode = "weekly" if times is None else ("leave" if not times else "available")
    date_starts = weekly_starts[str(day.weekday())] if times is None else times
    date_form = DateScheduleForm(request.POST if action == "date" else None, initial={
        "day": day, "mode": date_mode, "times": ", ".join(date_starts),
        "version": schedule_version((day.isoformat(), times)),
    })
    if action == "weekly" and weekly.is_valid():
        with transaction.atomic():
            live_week = list(doctor.weekly_slots.values_list("weekday", "slot_time"))
            if weekly.cleaned_data["version"] != schedule_version(live_week):
                weekly.add_error(None, "The weekly schedule changed. Reload before saving.")
            else:
                doctor.weekly_slots.all().delete()
                WeeklySlot.objects.bulk_create([
                    WeeklySlot(doctor=doctor, weekday=i, slot_time=start)
                    for i in range(7) for start in weekly.cleaned_data[str(i)]
                ])
                messages.success(request, "Weekly booking hours saved. Existing appointments keep their times.")
                return redirect(f"{request.path}?day={day.isoformat()}#weekly-schedule")
    if action == "date" and date_form.is_valid():
        data = date_form.cleaned_data
        with transaction.atomic():
            stored = doctor.date_schedules.filter(schedule_date=data["day"]).first()
            before = stored.slot_times if stored else None
            if data["version"] != schedule_version((data["day"].isoformat(), before)):
                date_form.add_error(None, "This date changed or a different date was selected. Load it before saving.")
            else:
                after = None if data["mode"] == "weekly" else ([] if data["mode"] == "leave" else data["times"])
                changed = 0
                if before != after:
                    if after is None:
                        stored.delete()
                        allowed = list(doctor.weekly_slots.filter(weekday=day.weekday()).values_list("slot_time", flat=True))
                    else:
                        DateSchedule.objects.update_or_create(doctor=doctor, schedule_date=day, defaults={"slot_times": after})
                        allowed = after
                    displaced = Appointment.objects.filter(
                        doctor=doctor, appointment_date=day, status="booked", consultation_started_at__isnull=True,
                    ).exclude(appointment_time__in=allowed)
                    for visit in displaced:
                        visit.status, visit.cancellation_reason = "cancelled", "leave" if after == [] else "hours"
                        visit.save(update_fields=["status", "cancellation_reason"])
                        queue_visit_email(visit, "cancellation")
                        changed += 1
                label = {"weekly": "Weekly hours restored", "available": "Custom hours saved",
                         "leave": "Doctor marked on leave"}[data["mode"]]
                messages.success(request, f"{label}. {changed} appointment(s) sent for rebooking.")
                return redirect(f"{request.path}?day={day.isoformat()}#date-schedule")
    leave_days = doctor.date_schedules.filter(schedule_date__gte=today, slot_times=[]).order_by("schedule_date")[:8]
    return render(request, "clinic/schedule.html", {
        "doctor": doctor, "weekly": weekly, "date_form": date_form, "day": day, "today": today,
        "leave_days": leave_days, "date_mode": date_mode, "date_start_count": len(date_starts),
    })


@roles_required("admin")
def operations(request):
    """Show clinic metrics, doctor management, and searchable visit history."""
    visits = allowed_visits(request.user)
    today = timezone.localdate()
    q = request.GET.get("q", "").strip()[:100]
    kind = request.GET.get("type")
    doctor_id = request.GET.get("doctor", "")
    patient_id = request.GET.get("patient", "")
    if q:
        visits = visits.filter(patient__full_name__icontains=q)
    if kind in {"clinic", "video"}:
        visits = visits.filter(consultation_type=kind)
    if doctor_id.isdecimal() and len(doctor_id) <= 18:
        visits = visits.filter(doctor_id=int(doctor_id))
    if patient_id.isdecimal() and len(patient_id) <= 18:
        visits = visits.filter(patient_id=int(patient_id))
    return render(request, "clinic/operations.html", {
        "doctors": Doctor.objects.select_related("user", "specialty"), "q": q, "kind": kind,
        "selected_doctor": doctor_id, "selected_patient": patient_id,
        "page": Paginator(visits, 20).get_page(request.GET.get("page")),
        "seen": Appointment.objects.filter(consultation_finished_at__date=today).count(),
        "waiting": Appointment.objects.filter(appointment_date=today, status="booked", checked_in_at__isnull=False,
                                               consultation_started_at__isnull=True).count(),
        "active": Appointment.objects.filter(status="booked", consultation_started_at__isnull=False).count(),
    })


@roles_required("admin")
def edit_doctor(request, pk=None):
    """Maintain doctor accounts and their professional profiles, including Cloudinary portraits."""
    doctor = get_object_or_404(Doctor.objects.select_related("user"), pk=pk) if pk else None
    data = request.POST if request.method == "POST" else None
    account = ProfileForm(data, instance=doctor.user) if doctor else AccountForm(data)
    details = DoctorForm(data, request.FILES or None, instance=doctor)
    if request.method == "POST":
        account_ok, profile_ok = account.is_valid(), details.is_valid()
        if account_ok and profile_ok:
            old_id = doctor.photo_public_id if doctor else ""
            new_id = ""
            profile = details.save(commit=False)
            try:
                if details.cleaned_data["photo"]:
                    profile.photo_url, new_id = upload_photo(details.cleaned_data["photo"])
                    profile.photo_public_id = new_id
                elif details.cleaned_data["remove_photo"]:
                    profile.photo_url = profile.photo_public_id = ""
            except ValidationError as error:
                details.add_error("photo", error)
            else:
                try:
                    with transaction.atomic():
                        user = account.save(commit=False)
                        user.role = "doctor"
                        user.save()
                        profile.user = user
                        profile.save()
                        if old_id != profile.photo_public_id:
                            transaction.on_commit(lambda: delete_photo(old_id))
                except IntegrityError:
                    delete_photo(new_id)
                    account.add_error("email", "An account already uses this email.")
                else:
                    messages.success(request, "Doctor profile saved.")
                    return redirect("operations")
    return render(request, "clinic/doctor_form.html", {
        "account": account, "details": details, "doctor": doctor, "title": "Edit doctor" if doctor else "Add a doctor",
    })


@roles_required("admin")
@require_POST
def delete_doctor(request, pk):
    """Remove a doctor account once active consultations and reservations are resolved."""
    with transaction.atomic():
        doctor = get_object_or_404(Doctor.objects.select_related("user"), pk=pk)
        if doctor.appointments.exists() or payment_holds().filter(doctor=doctor).exists():
            messages.error(request, "This doctor has appointment records or an open checkout and cannot be deleted.")
        else:
            old_id = doctor.photo_public_id
            doctor.user.delete()
            transaction.on_commit(lambda: delete_photo(old_id))
            messages.success(request, "Doctor account removed.")
    return redirect("operations")


@roles_required("admin")
def doctor_timing(request, pk):
    """Update the default consultation range used before enough real durations exist."""
    doctor = get_object_or_404(Doctor, pk=pk)
    form = TimingForm(request.POST if request.method == "POST" else None, instance=doctor)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Consultation timing defaults saved.")
        return redirect("operations")
    return render(request, "clinic/form_page.html", {"title": f"Consultation timing for {doctor.user}", "form": form})


@roles_required("admin")
def add_receptionist(request):
    """Create a front-desk login through the same password-validated account form."""
    form = AccountForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        account = form.save(commit=False)
        account.role = "receptionist"
        try:
            account.save()
        except IntegrityError:
            form.add_error("email", "An account already uses this email.")
        else:
            messages.success(request, "Receptionist account created.")
            return redirect("operations")
    return render(request, "clinic/form_page.html", {"title": "Add receptionist", "form": form, "submit": "Create account"})


@roles_required("admin")
def specialties(request, pk=None):
    """Create, rename, or remove specialties while preserving referenced records."""
    specialty = get_object_or_404(Specialty, pk=pk) if pk else None
    action = request.POST.get("action") if request.method == "POST" else None
    form = SpecialtyForm(request.POST if request.method == "POST" and action != "delete" else None, instance=specialty)
    if action == "delete" and specialty:
        try:
            specialty.delete()
        except ProtectedError:
            messages.error(request, "This specialty is used by doctors or questions.")
        else:
            messages.success(request, "Specialty removed.")
        return redirect("specialties")
    if form.is_bound and form.is_valid():
        try:
            form.save()
        except IntegrityError:
            form.add_error("name", "That specialty already exists.")
        else:
            messages.success(request, "Specialty saved.")
            return redirect("specialties")
    return render(request, "clinic/specialties.html", {"form": form, "specialty": specialty,
                                                      "specialties": Specialty.objects.all()})


@roles_required("admin", "doctor")
def patients(request):
    """List patients in the clinic or the signed-in doctor's current caseload."""
    query = request.GET.get("q", "").strip()[:100]
    patients_list = User.objects.filter(role="patient")
    if request.user.role == "doctor":
        caseload = Appointment.objects.filter(patient=OuterRef("pk"), doctor__user=request.user, removed_from_caseload=False)
        patients_list = patients_list.filter(Exists(caseload)).annotate(
            visit_count=Count("appointments", filter=Q(appointments__doctor__user=request.user)),
        )
    else:
        patients_list = patients_list.annotate(visit_count=Count("appointments"))
    if query:
        patients_list = patients_list.filter(Q(full_name__icontains=query) | Q(phone__icontains=query) | Q(email__icontains=query))
    return render(request, "clinic/patients.html", {
        "page": Paginator(patients_list.order_by("full_name", "pk"), 25).get_page(request.GET.get("page")), "q": query,
    })


@roles_required("admin", "doctor")
@require_POST
def remove_patient(request, pk):
    """Remove a doctor-patient relationship or delete a patient account as administrator."""
    with transaction.atomic():
        patient = get_object_or_404(User, pk=pk, role="patient")
        visits = allowed_visits(request.user).filter(patient=patient)
        if request.user.role == "doctor" and not visits.exists():
            return render(request, "403.html", status=403)
        if request.user.role == "admin" and (visits.exists() or payment_holds().filter(patient=patient).exists()):
            messages.error(request, "This patient has appointment records or an open checkout and cannot be deleted.")
        elif visits.filter(status="booked", consultation_started_at__isnull=False).exists():
            messages.error(request, "Finish the active consultation before removing this patient.")
        elif request.user.role == "admin":
            patient.delete()
            messages.success(request, "Patient account removed.")
        else:
            for visit in visits:
                visit.removed_from_caseload = True
                if visit.status == "booked":
                    visit.status, visit.cancellation_reason = "cancelled", "doctor"
                    queue_visit_email(visit, "cancellation")
                visit.save(update_fields=["removed_from_caseload", "status", "cancellation_reason"])
            messages.success(request, "Patient removed from your caseload. Prior notes remain in the visit history.")
    return redirect("patients")


def report_delivery(request, log_ids):
    """Report actual backend outcomes, including local previews."""
    logs = EmailLog.objects.filter(pk__in=log_ids)
    if not log_ids:
        messages.warning(request, "No emails sent. Select a scheduled visit with an email address and check its delivery status.")
        return
    sent = logs.filter(status="sent")
    previews = sent.filter(detail="Printed to the development console.").count()
    if previews:
        messages.info(request, f"Email previews printed in the server terminal: {previews}. Inbox delivery is off.")
    delivered = sent.count() - previews
    if delivered:
        messages.success(request, f"Emails sent: {delivered}.")
    if logs.filter(status="failed").exists():
        messages.error(request, "Some emails failed. Check delivery activity below and retry.")
    if logs.filter(status="skipped").exists():
        messages.warning(request, "Some emails were skipped. See delivery activity for the reason.")
    if logs.filter(status__in=["pending", "sending"]).exists():
        messages.info(request, "Email delivery is pending. Refresh to check the result.")


@roles_required("admin")
def reminders(request):
    """Show upcoming appointments and send individual reminders after committing the email logs."""
    raw_day = request.GET.get("date", "")
    day = requested_date(raw_day)
    query = request.GET.get("q", "").strip()[:100]
    now = timezone.localtime()
    visits = allowed_visits(request.user).filter(
        appointment_date__gte=now.date(), status="booked", consultation_started_at__isnull=True,
    ).exclude(appointment_date=now.date(), appointment_time__lte=now.time())
    if raw_day and not day:
        messages.error(request, "Choose a valid appointment date.")
        visits = visits.none()
    elif day:
        visits = visits.filter(appointment_date=day)
    if query:
        visits = visits.filter(Q(patient__full_name__icontains=query) | Q(patient__email__icontains=query)
                               | Q(patient__phone__icontains=query))
    latest = EmailLog.objects.filter(appointment=OuterRef("pk"), event="reminder").order_by("-pk")
    visits = visits.annotate(
        delivery=Subquery(latest.values("status")[:1]), last_log=Subquery(latest.values("pk")[:1]),
        delivery_detail=Subquery(latest.values("detail")[:1]),
    ).order_by("appointment_date", "appointment_time", "pk")

    if request.method == "POST":
        retry = request.POST.get("retry", "")
        logs = []
        if retry.isdecimal() and len(retry) <= 18:
            if EmailLog.objects.filter(pk=int(retry), status="failed").update(status="pending", detail=""):
                deliver_visit_email(int(retry))
                logs.append(int(retry))
        else:
            single = request.POST.get("send") or request.POST.get("resend_visit")
            selection = [single] if single else request.POST.getlist("visits")
            ids = {int(pk) for pk in selection if pk.isdecimal() and len(pk) <= 18}
            with transaction.atomic():
                for visit in visits.filter(pk__in=ids):
                    if not visit.patient.email or visit.delivery in {"pending", "sending"}:
                        continue
                    if visit.delivery == "sent":
                        # A second submission of the same resend form must not send twice.
                        if (request.POST.get("resend_visit") != str(visit.pk)
                                or request.POST.get(f"last_{visit.pk}") != str(visit.last_log)):
                            continue
                    logs.append(queue_visit_email(visit, "reminder").pk)
            if logs and len(logs) < len(ids):
                messages.warning(request, "Some selections were no longer eligible for a reminder.")
        report_delivery(request, logs)
        return redirect(request.get_full_path())

    page = Paginator(visits, 20).get_page(request.GET.get("page"))
    return render(request, "clinic/reminders.html", {
        "day": day, "today": now.date(), "q": query, "visits": page.object_list, "page": page,
        "preview": settings.EMAIL_BACKEND == "django.core.mail.backends.console.EmailBackend",
        "logs": EmailLog.objects.select_related("appointment__patient")[:50],
    })
