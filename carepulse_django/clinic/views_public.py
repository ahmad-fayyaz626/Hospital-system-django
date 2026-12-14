from django import forms
from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Avg, Count, Exists, Max, OuterRef, Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.generic import DetailView

from .booking import available_times, next_available_day
from .context import WORKSPACES
from .forms import AccountForm, DoctorSelfForm, ProfileForm
from .models import DateSchedule, Doctor, Question, Review, Specialty
from .photos import delete_photo, upload_photo

CONCERNS = {
    "Acne": "Dermatology", "Toothache": "Dentistry", "Joint pain": "Orthopedics",
    "Headaches": "Neurology", "Child health": "Pediatrics", "Blood pressure": "Cardiology",
    "Eye check-up": "Ophthalmology", "General check-up": "General Medicine",
}


class DirectoryFilters(forms.Form):
    q = forms.CharField(required=False, max_length=100)
    specialty = forms.ModelChoiceField(queryset=Specialty.objects.all(), required=False)
    date = forms.DateField(required=False)
    today = forms.BooleanField(required=False)
    open = forms.BooleanField(required=False)
    video = forms.BooleanField(required=False)
    gender = forms.CharField(required=False, max_length=24)
    max_fee = forms.DecimalField(required=False, min_value=0, max_digits=10, decimal_places=2)
    rating = forms.IntegerField(required=False, min_value=1, max_value=5)
    sort = forms.ChoiceField(required=False, choices=[
        ("name", "Name"), ("fee", "Lowest fee"), ("experience", "Most experienced"), ("rating", "Highest rated"),
    ])
    layout = forms.ChoiceField(required=False, choices=[("grid", "Cards"), ("list", "List")])


def home(request):
    """Render the original doctor's directory sections with validated public filters."""
    patient = request.user if getattr(request.user, "role", None) == "patient" else None
    filters = DirectoryFilters(request.GET)
    filters.is_valid()
    data = filters.cleaned_data
    today = timezone.localdate()
    day = max(data.get("date") or today, today) if not data.get("today") else today
    doctors = Doctor.objects.filter(user__is_active=True).select_related("user", "specialty").annotate(
        stars=Avg("reviews__rating", filter=Q(reviews__status="approved")),
        review_count=Count("reviews", filter=Q(reviews__status="approved")),
        on_leave=Exists(DateSchedule.objects.filter(doctor_id=OuterRef("pk"), schedule_date=day, slot_times=[])),
    )
    query = data.get("q")
    if query:
        for term in query.split():
            concerns = {specialty for concern, specialty in CONCERNS.items() if term.lower() in concern.lower()}
            doctors = doctors.filter(Q(user__full_name__icontains=term) | Q(specialty__name__icontains=term)
                                     | Q(qualification__icontains=term) | Q(biography__icontains=term)
                                     | Q(specialty__name__in=concerns))
    if data.get("specialty"):
        doctors = doctors.filter(specialty=data["specialty"])
    if data.get("video"):
        doctors = doctors.filter(offers_video=True, video_fee__gte=1)
    if data.get("gender"):
        doctors = doctors.filter(gender=data["gender"])
    if data.get("max_fee") is not None:
        doctors = doctors.filter(fee__lte=data["max_fee"])
    if data.get("rating"):
        doctors = doctors.filter(stars__gte=data["rating"])
    order = {"fee": "fee", "experience": "-experience_years", "rating": "-stars"}
    doctors = doctors.order_by(order.get(data.get("sort"), "user__full_name"), "user__full_name")
    if data.get("open") or data.get("today"):
        matching = []
        for doctor in doctors:
            doctor.open_times = available_times(doctor, day, patient)
            if doctor.open_times:
                matching.append(doctor)
        doctors = matching
    page = Paginator(doctors, 9).get_page(request.GET.get("page"))
    for doctor in page:
        if not hasattr(doctor, "open_times"):
            doctor.open_times = available_times(doctor, day, patient)
        if not doctor.open_times:
            doctor.next_day = next_available_day(doctor, day, patient)
    staffed = set(Doctor.objects.filter(user__is_active=True).values_list("specialty__name", flat=True))
    return render(request, "clinic/home.html", {
        "doctors": page.object_list, "page": page, "filters": data, "filter_errors": filters.errors,
        "day": day, "today": today, "concerns": [name for name, specialty in CONCERNS.items() if specialty in staffed],
        "specialties": Specialty.objects.all(),
        "recent_questions": Question.objects.filter(status="approved", answers__isnull=False).distinct()
                              .select_related("specialty").order_by("-id")[:3],
        "recent_reviews": Review.objects.filter(status="approved").select_related("doctor__user")[:4],
    })


class DoctorDetail(DetailView):
    """Show a public doctor profile, published reviews, and the next available times."""
    model = Doctor
    queryset = Doctor.objects.filter(user__is_active=True).select_related("user", "specialty")
    template_name = "clinic/doctor_detail.html"
    context_object_name = "doctor"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        try:
            requested = parse_date(self.request.GET.get("date", ""))
        except ValueError:
            requested = None
        today = timezone.localdate()
        day = max(requested or today, today)
        patient = self.request.user if getattr(self.request.user, "role", None) == "patient" else None
        times = available_times(self.object, day, patient)
        answered_questions = Question.objects.filter(status="approved", answers__doctor=self.object).annotate(
            latest_answer=Max("answers__created_at"), reply_count=Count("answers"),
        ).order_by("-latest_answer", "-pk")[:5]
        context.update(day=day, today=today, times=times,
                       on_leave=self.object.date_schedules.filter(schedule_date=day, slot_times=[]).exists(),
                       next_day=None if times else next_available_day(self.object, day, patient),
                       reviews=self.object.reviews.filter(status="approved"),
                       answered_questions=answered_questions)
        return context


def signup(request):
    """Create a patient login with Django's password validation and hashing."""
    if request.user.is_authenticated:
        return redirect("workspace")
    form = AccountForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            form.save()
        except IntegrityError:
            form.add_error("email", "An account already uses this email.")
        else:
            messages.success(request, "Your patient account is ready. Sign in to book a visit.")
            return redirect("login")
    return render(request, "clinic/form_page.html", {"title": "Create a patient account", "form": form,
                                                     "submit": "Create account", "signup": True})


@login_required
def workspace(request):
    """Send each role to its clinic workspace after login."""
    return redirect(WORKSPACES[request.user.role])


@login_required
def profile(request):
    """Update account details, the doctor's own profile, or the current password."""
    user = request.user
    doctor = getattr(user, "doctor", None)
    action = request.POST.get("action") if request.method == "POST" else None
    account = ProfileForm(request.POST if action == "account" else None, instance=user)
    password = PasswordChangeForm(user, request.POST if action == "password" else None)
    password.fields["old_password"].widget.attrs.pop("autofocus", None)
    doctor_form = DoctorSelfForm(request.POST if action == "doctor" else None,
                                 request.FILES if action == "doctor" else None, instance=doctor) if doctor else None
    if action == "account" and account.is_valid():
        try:
            user.save(update_fields=account.Meta.fields)
        except IntegrityError:
            account.add_error("email", "An account already uses this email.")
        else:
            messages.success(request, "Profile updated.")
            return redirect("profile")
    if action == "password" and password.is_valid():
        update_session_auth_hash(request, password.save())
        messages.success(request, "Password changed.")
        return redirect("profile")
    if action == "doctor" and doctor_form and doctor_form.is_valid():
        old_id = doctor.photo_public_id
        photo = doctor_form.cleaned_data["photo"]
        try:
            if photo:
                doctor.photo_url, doctor.photo_public_id = upload_photo(photo)
            elif doctor_form.cleaned_data["remove_photo"]:
                doctor.photo_url = doctor.photo_public_id = ""
        except ValidationError as error:
            doctor_form.add_error("photo", error)
        else:
            with transaction.atomic():
                fields = list(doctor_form.Meta.fields)
                if photo or doctor_form.cleaned_data["remove_photo"]:
                    fields.extend(["photo_url", "photo_public_id"])
                doctor.save(update_fields=fields)
                if old_id != doctor.photo_public_id:
                    transaction.on_commit(lambda: delete_photo(old_id))
            messages.success(request, "Doctor profile updated.")
            return redirect("profile")
    return render(request, "clinic/profile.html", {"account": account, "password": password, "doctor_form": doctor_form})
