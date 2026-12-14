from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers

from .models import Appointment


def private_pages(get_response):
    """Keep appointment details and authenticated responses out of browser caches."""
    def middleware(request):
        response = get_response(request)
        if request.user.is_authenticated or request.session.get("question_owner"):
            add_never_cache_headers(response)
        return response
    return middleware


def roles_required(*roles):
    """Redirect guests to login and reject signed-in users with the wrong role."""
    def decorate(view):
        @login_required
        @wraps(view)
        def checked(request, *args, **kwargs):
            if request.user.role not in roles:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return checked
    return decorate


def allowed_visits(user):
    """Return only visits this account can open."""
    visits = Appointment.objects.select_related("patient", "doctor__user", "doctor__specialty")
    if user.role == "patient":
        return visits.filter(patient=user, patient_deleted=False)
    if user.role == "doctor":
        return visits.filter(doctor__user=user)
    if user.role in {"admin", "receptionist"}:
        return visits
    return visits.none()


def get_visit(user, pk):
    return get_object_or_404(allowed_visits(user), pk=pk)
