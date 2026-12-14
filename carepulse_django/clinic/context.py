from django.conf import settings
from django.urls import reverse

from .models import Doctor, Specialty

WORKSPACES = {
    "patient": "patient_dashboard", "doctor": "doctor_dashboard",
    "admin": "operations", "receptionist": "reception",
}
LINKS = {
    "patient": [("patient_dashboard", "My appointments"), ("questions", "Ask a doctor"), ("reviews", "Reviews")],
    "doctor": [("doctor_dashboard", "My schedule"), ("my_schedule", "Booking hours"), ("patients", "My patients"),
               ("questions", "Specialty questions"), ("reviews", "My reviews")],
    "receptionist": [("reception", "Front desk")],
    "admin": [("operations", "Clinic operations"), ("reception", "Front desk"), ("patients", "Patients"),
              ("specialties", "Specialties"), ("reminders", "Email reminders"),
              ("questions", "Question moderation"), ("reviews", "Review moderation")],
}


def navigation(request):
    """Supply shared header, footer and workspace links for the current role."""
    role = request.user.role if request.user.is_authenticated else "guest"
    return {
        "clinic_role": role, "workspace_name": WORKSPACES.get(role),
        "online_checkout_available": settings.STRIPE_ENABLED,
        "portal_links": [(reverse(name), label) for name, label in LINKS.get(role, [])],
        "nav_specialties": Specialty.objects.all()[:8],
        "nav_doctors": Doctor.objects.filter(user__is_active=True).select_related("user", "specialty")[:3],
    }
