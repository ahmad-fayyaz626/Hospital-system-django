import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import EmailLog

logger = logging.getLogger(__name__)

VISIT_EMAILS = {
    "confirmation": ("Appointment confirmed", "Your CarePulse visit is booked.", "Open appointment slip"),
    "reschedule": ("Appointment rescheduled", "Your CarePulse visit has a new date or time.", "Open updated slip"),
    "cancellation": ("Appointment cancelled", "Your CarePulse visit has been cancelled.", "View appointment"),
    "review": ("Review your consultation", "Tell us about your recent visit to CarePulse.", "Write a review"),
    "reminder": ("Appointment reminder", "Your CarePulse appointment is coming up.", "Open appointment slip"),
}


def send_clinic_email(recipient, context):
    """Send branded HTML with a plain-text version for mail clients that need it."""
    message = EmailMultiAlternatives(
        context["subject"], render_to_string("clinic/email/notification.txt", context),
        settings.DEFAULT_FROM_EMAIL, [recipient],
    )
    message.attach_alternative(render_to_string("clinic/email/notification.html", context), "text/html")
    return message.send()


def queue_visit_email(visit, event, deliver_now=True):
    log = EmailLog.objects.create(appointment=visit, event=event)
    if deliver_now:
        transaction.on_commit(lambda: deliver_visit_email(log.pk), robust=True)
    return log


def deliver_visit_email(log_id):
    """Claim one email, send after the appointment commits, and record the result."""
    if not EmailLog.objects.filter(pk=log_id, status="pending").update(status="sending", detail=""):
        return
    log = EmailLog.objects.select_related(
        "appointment__patient", "appointment__doctor__user", "appointment__doctor__specialty",
    ).filter(pk=log_id).first()
    if not log:
        return
    visit = log.appointment
    if log.event == "reminder" and (visit.consultation_started_at or visit.starts_at <= timezone.now()):
        EmailLog.objects.filter(pk=log_id).update(status="skipped", detail="The appointment has already started.")
        return
    if not visit.patient.email or (log.event in {"confirmation", "reschedule", "reminder"} and visit.status != "booked"):
        EmailLog.objects.filter(pk=log_id).update(status="skipped", detail="No patient email or visit no longer booked.")
        return

    try:
        subject, summary, button = VISIT_EMAILS[log.event]
        route = "submit_review" if log.event == "review" else "appointment_slip"
        upcoming = log.event in {"confirmation", "reschedule", "reminder"}
        if upcoming:
            guidance = (
                "On the appointment date, open your slip to check in and join the video consultation."
                if visit.consultation_type == "video"
                else "Show your appointment token at reception when you arrive."
            )
        elif log.event == "cancellation":
            guidance = "Open your appointment for cancellation details and any payment updates."
        else:
            guidance = "Your feedback helps us improve the patient experience."
        count = send_clinic_email(visit.patient.email, {
            "subject": subject, "summary": summary, "button": button, "guidance": guidance,
            "name": visit.patient.full_name, "visit": visit, "show_token": upcoming,
            "time_zone": settings.TIME_ZONE, "url": settings.APP_URL + reverse(route, args=[visit.pk]),
        })
        detail = {
            "django.core.mail.backends.console.EmailBackend": "Printed to the development console.",
            "django.core.mail.backends.smtp.EmailBackend": "Accepted by the SMTP server.",
        }.get(settings.EMAIL_BACKEND, "")
        status, detail = ("sent", detail) if count else ("failed", "The email backend sent no messages.")
    except Exception as exc:
        logger.warning("CarePulse email delivery failed for log %s (%s)", log_id, type(exc).__name__)
        status, detail = "failed", "Email could not be sent. Check the mail settings and retry."
    EmailLog.objects.filter(pk=log_id).update(status=status, detail=detail)
