from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .forms import AccountForm
from .models import (Answer, Appointment, DateSchedule, Doctor, EmailLog, FollowUp, PaymentAttempt,
                     Question, QueueEvent, Review, Specialty, User, WeeklySlot)


@admin.register(User)
class ClinicUserAdmin(UserAdmin):
    add_form = AccountForm
    ordering = ["email"]
    list_display = ["email", "full_name", "role", "is_active"]
    list_filter = ["role", "is_active", "is_staff"]
    search_fields = ["email", "full_name", "phone"]
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Clinic account", {"fields": ("full_name", "phone", "role")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Access history", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("full_name", "email", "phone", "password1", "password2")}),)


@admin.register(Doctor)
class DoctorAdmin(admin.ModelAdmin):
    list_display = ["user", "specialty", "fee", "offers_video", "video_fee"]
    list_filter = ["specialty"]


@admin.register(Appointment, PaymentAttempt, EmailLog, QueueEvent)
class WorkflowRecordAdmin(admin.ModelAdmin):
    """Expose an audit trail while keeping writes in the guided clinic workflows."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


admin.site.register([Specialty, WeeklySlot, DateSchedule, Question, Answer, FollowUp, Review])
admin.site.site_header = "CarePulse Clinic administration"
