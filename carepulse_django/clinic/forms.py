import calendar
import re
from datetime import time

from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.utils import timezone
from django.utils.dateformat import time_format

from .models import Answer, Appointment, Doctor, FollowUp, Question, Review, Specialty, User

DATE = forms.DateInput(attrs={"type": "date"})
GENDERS = [(label, label) for label in ["Female", "Male", "Other", "Prefer not to say"]]
PHONE = {"regex": r"^[0-9+\-\s]{7,20}$", "max_length": 20,
         "error_messages": {"invalid": "Enter a valid phone number."}}


class LoginForm(AuthenticationForm):
    username = forms.EmailField(label="Email address", max_length=150, widget=forms.EmailInput(attrs={"autofocus": True}))

    def clean_username(self):
        return self.cleaned_data["username"].lower()


class AccountForm(UserCreationForm):
    email = forms.EmailField(max_length=150)
    full_name = forms.CharField(min_length=3, max_length=100)
    phone = forms.RegexField(**PHONE)

    class Meta:
        model = User
        fields = ["full_name", "email", "phone"]

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exists():
            raise forms.ValidationError("An account already uses this email.")
        return email


class ProfileForm(forms.ModelForm):
    email = forms.EmailField(max_length=150)
    full_name = forms.CharField(min_length=3, max_length=100)
    phone = forms.RegexField(**PHONE)

    class Meta:
        model = User
        fields = ["full_name", "email", "phone"]

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("An account already uses this email.")
        return email


class BookingDoctorSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if value:
            doctor = value.instance
            option["attrs"]["data-clinic-fee"] = str(doctor.fee)
            option["attrs"]["data-video-fee"] = str(doctor.video_fee) if doctor.accepts_video_bookings else ""
        return option


class BookingForm(forms.Form):
    doctor = forms.ModelChoiceField(queryset=Doctor.objects.filter(user__is_active=True).select_related("user", "specialty"), widget=BookingDoctorSelect)
    appointment_date = forms.DateField(label="Appointment date", widget=DATE)
    appointment_time = forms.TimeField(label="Available start time", widget=forms.Select())
    consultation_type = forms.ChoiceField(choices=Appointment.VisitType, initial="clinic")
    payment_method = forms.ChoiceField(choices=[("clinic", "Pay at reception"), ("online", "Pay online")])
    reason = forms.CharField(max_length=255, required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, times=(), online=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["appointment_time"].widget.choices = [
            ("", "Choose a time"), *((start.strftime("%H:%M"), time_format(start, "g:i A")) for start in times)
        ]
        if not online:
            self.fields["payment_method"].choices = [("clinic", "Pay at reception")]

    def clean_appointment_date(self):
        day = self.cleaned_data["appointment_date"]
        if day < timezone.localdate():
            raise forms.ValidationError("Choose today or a future date.")
        return day

    def clean(self):
        data = super().clean()
        if data.get("consultation_type") == "video":
            if data.get("payment_method") != "online":
                self.add_error("payment_method", "Video visits require online payment.")
            doctor = data.get("doctor")
            if doctor and not doctor.accepts_video_bookings:
                self.add_error("consultation_type", "This doctor does not offer video visits.")
        return data


class DeskBookingForm(BookingForm):
    consultation_type = None
    payment_method = None
    patient = forms.ModelChoiceField(queryset=User.objects.none())

    field_order = ["patient", "doctor", "appointment_date", "appointment_time", "reason"]

    def __init__(self, *args, patients, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["patient"].queryset = patients


class PhonePatientForm(forms.ModelForm):
    full_name = forms.CharField(min_length=3, max_length=100)
    phone = forms.RegexField(**PHONE)

    class Meta:
        model = User
        fields = ["full_name", "phone"]


class ChangeTimeForm(forms.Form):
    appointment_date = forms.DateField(widget=DATE)
    appointment_time = forms.TimeField(widget=forms.TimeInput(attrs={"type": "time"}))


class TokenForm(forms.Form):
    token = forms.CharField(label="Appointment token", max_length=32, widget=forms.TextInput(attrs={
        "placeholder": "CP-000123", "autocomplete": "off", "autocapitalize": "characters", "spellcheck": "false",
    }))

    def clean_token(self):
        code = self.cleaned_data["token"].upper()
        if not re.fullmatch(r"CP-[0-9]{6,18}", code):
            raise forms.ValidationError("Enter the token from the appointment slip.")
        return code


class NotesForm(forms.Form):
    notes = forms.CharField(max_length=10000, required=False, label="Consultation notes",
                            widget=forms.Textarea(attrs={"rows": 5}))


def parse_times(value):
    if not value.strip():
        return []
    starts = {part.strip() for part in value.split(",")}
    if any(not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", start) for start in starts):
        raise forms.ValidationError("Use 24-hour times separated by commas, such as 09:00, 14:30.")
    return sorted(starts)


class WeeklyForm(forms.Form):
    version = forms.CharField(widget=forms.HiddenInput)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for weekday, label in enumerate(calendar.day_name):
            self.fields[str(weekday)] = forms.CharField(label=label, required=False, max_length=1440)

    def clean(self):
        data = super().clean()
        for weekday in range(7):
            field = str(weekday)
            if field in data:
                try:
                    data[field] = [time.fromisoformat(start) for start in parse_times(data[field])]
                except forms.ValidationError as exc:
                    self.add_error(field, exc)
        return data


class DateScheduleForm(forms.Form):
    version = forms.CharField(widget=forms.HiddenInput)
    day = forms.DateField(widget=forms.HiddenInput)
    mode = forms.ChoiceField(
        choices=[("weekly", "Use weekly hours"), ("available", "Custom start times"), ("leave", "Doctor on leave")],
        widget=forms.RadioSelect,
    )
    times = forms.CharField(required=False, max_length=1000, label="Start times")

    def clean_day(self):
        day = self.cleaned_data["day"]
        if day < timezone.localdate():
            raise forms.ValidationError("Choose today or a future date.")
        return day

    def clean(self):
        data = super().clean()
        if data.get("mode") == "available" and "times" in data:
            try:
                data["times"] = parse_times(data["times"])
                if not data["times"]:
                    self.add_error("times", "Enter at least one start time.")
            except forms.ValidationError as exc:
                self.add_error("times", exc)
        return data


class DoctorForm(forms.ModelForm):
    gender = forms.ChoiceField(choices=[("", "Select")]+GENDERS, required=False)
    photo = forms.ImageField(required=False, help_text="JPEG, PNG or WebP up to 2 MB.")
    remove_photo = forms.BooleanField(required=False)

    class Meta:
        model = Doctor
        fields = ["specialty", "qualification", "experience_years", "gender", "fee", "offers_video", "video_fee",
                  "biography", "credentials_verified"]
        widgets = {"biography": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "offers_video": "Allow patients to book video consultations during your published hours.",
            "video_fee": "Required when video visits are offered. Patients pay online when they book.",
        }

    def clean(self):
        data = super().clean()
        if data.get("offers_video") and "video_fee" in data and data["video_fee"] is None:
            self.add_error("video_fee", "Enter a video fee to offer video visits.")
        return data

    def clean_photo(self):
        photo = self.cleaned_data["photo"]
        if photo and (photo.size > 2 * 1024 * 1024 or photo.image.format not in {"JPEG", "PNG", "WEBP"}):
            raise forms.ValidationError("Upload a JPEG, PNG or WebP image up to 2 MB.")
        return photo


class DoctorSelfForm(DoctorForm):
    class Meta(DoctorForm.Meta):
        fields = ["fee", "offers_video", "video_fee", "biography"]


class TimingForm(forms.ModelForm):
    queue_min_minutes = forms.IntegerField(min_value=5, max_value=120)
    queue_max_minutes = forms.IntegerField(min_value=5, max_value=120)

    class Meta:
        model = Doctor
        fields = ["queue_min_minutes", "queue_max_minutes"]

    def clean_queue_max_minutes(self):
        low = self.cleaned_data.get("queue_min_minutes")
        high = self.cleaned_data["queue_max_minutes"]
        if low and high < low:
            raise forms.ValidationError("The maximum must be at least the minimum.")
        return high


class SpecialtyForm(forms.ModelForm):
    class Meta:
        model = Specialty
        fields = ["name"]


class QuestionForm(forms.ModelForm):
    gender = forms.ChoiceField(choices=GENDERS)
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = Question
        fields = ["specialty", "title", "details", "age", "gender", "notification_email"]
        widgets = {"details": forms.Textarea(attrs={"rows": 5})}


class QuestionEditForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = ["title", "details"]


class AnswerForm(forms.ModelForm):
    class Meta:
        model = Answer
        fields = ["answer", "offer"]
        labels = {"offer": "Offer an appointment"}
        widgets = {"answer": forms.Textarea(attrs={"rows": 3})}


class FollowUpForm(forms.ModelForm):
    website = forms.CharField(required=False, widget=forms.HiddenInput)

    class Meta:
        model = FollowUp
        fields = ["message"]
        widgets = {"message": forms.Textarea(attrs={"rows": 3})}


class ReviewForm(forms.ModelForm):
    class Meta:
        model = Review
        fields = ["rating", "title", "comment"]
        widgets = {"rating": forms.Select(choices=[(number, f"{number} / 5") for number in range(1, 6)]),
                   "comment": forms.Textarea(attrs={"rows": 4})}
