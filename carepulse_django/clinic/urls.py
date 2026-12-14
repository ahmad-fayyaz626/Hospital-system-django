from django.contrib.auth import views as auth_views
from django.urls import path

from . import views_board as board
from . import views_public as public
from . import views_staff as staff
from . import views_visits as visits
from .forms import LoginForm

urlpatterns = [
    path("", public.home, name="home"),
    path("doctors/<int:pk>/", public.DoctorDetail.as_view(), name="doctor_detail"),
    path("workspace/", public.workspace, name="workspace"),
]

account_urls = [
    path("login/", auth_views.LoginView.as_view(
        template_name="clinic/login.html", authentication_form=LoginForm,
    ), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("signup/", public.signup, name="signup"),
    path("profile/", public.profile, name="profile"),
]

appointment_urls = [
    path("", visits.patient_dashboard, name="patient_dashboard"),
    path("book/", visits.book_appointment, name="book_appointment"),
    path("slots/", visits.slots, name="slots"),
    path("<int:pk>/", visits.appointment_slip, name="appointment_slip"),
    path("<int:pk>/cancel/", visits.cancel_appointment, name="cancel_appointment"),
    path("<int:pk>/history/", visits.appointment_history, name="appointment_history"),
    path("<int:pk>/reschedule/", visits.reschedule_visit, name="reschedule_visit"),
    path("<int:pk>/video-check-in/", visits.video_check_in, name="video_check_in"),
    path("payment/<str:reference>/", visits.payment_status, name="payment_status"),
]

integration_urls = [
    path("stripe/webhook/", visits.stripe_webhook, name="stripe_webhook"),
]

queue_urls = [
    path("status/", visits.queue_status, name="queue_status"),
    path("check-in/", visits.check_in, name="check_in"),
    path("<int:pk>/attendance/", visits.correct_attendance, name="correct_attendance"),
    path("<int:pk>/collect/", visits.collect_fee, name="collect_fee"),
]

doctor_urls = [
    path("", visits.doctor_dashboard, name="doctor_dashboard"),
    path("hours/", staff.doctor_schedule, name="my_schedule"),
    path("visits/<int:pk>/start/", visits.start_consultation, name="start_consultation"),
    path("visits/<int:pk>/complete/", visits.complete_consultation, name="complete_consultation"),
]

reception_urls = [
    path("", staff.reception, name="reception"),
    path("rebook/<int:previous_pk>/", staff.reception, name="rebook_visit"),
]

staff_urls = [
    path("", staff.operations, name="operations"),
    path("doctors/add/", staff.edit_doctor, name="add_doctor"),
    path("doctors/<int:pk>/edit/", staff.edit_doctor, name="edit_doctor"),
    path("doctors/<int:pk>/delete/", staff.delete_doctor, name="delete_doctor"),
    path("doctors/<int:pk>/hours/", staff.doctor_schedule, name="doctor_schedule"),
    path("doctors/<int:pk>/timing/", staff.doctor_timing, name="doctor_timing"),
    path("receptionists/add/", staff.add_receptionist, name="add_receptionist"),
    path("specialties/", staff.specialties, name="specialties"),
    path("specialties/<int:pk>/", staff.specialties, name="edit_specialty"),
    path("patients/", staff.patients, name="patients"),
    path("patients/<int:pk>/remove/", staff.remove_patient, name="remove_patient"),
    path("reminders/", staff.reminders, name="reminders"),
]

question_urls = [
    path("", board.questions, name="questions"),
    path("ask/", board.ask_question, name="ask_question"),
    path("<int:pk>/", board.question_thread, name="question_thread"),
    path("<int:pk>/moderate/", board.moderate_question, name="moderate_question"),
    path("reply/<str:kind>/<int:pk>/moderate/", board.moderate_reply, name="moderate_reply"),
]

review_urls = [
    path("", board.reviews, name="reviews"),
    path("visit/<int:pk>/", board.submit_review, name="submit_review"),
    path("<int:pk>/moderate/", board.moderate_review, name="moderate_review"),
]
