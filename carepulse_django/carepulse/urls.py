from django.contrib import admin
from django.urls import include, path
from django.templatetags.static import static
from django.views.generic import RedirectView

from clinic import urls as clinic_urls

urlpatterns = [
    path("favicon.ico", RedirectView.as_view(url=static("clinic/images/carepulse-mark.svg"))),
    path("django-admin/", admin.site.urls),
    path("account/", include(clinic_urls.account_urls)),
    path("appointments/", include(clinic_urls.appointment_urls)),
    path("integrations/", include(clinic_urls.integration_urls)),
    path("queue/", include(clinic_urls.queue_urls)),
    path("doctor/", include(clinic_urls.doctor_urls)),
    path("front-desk/", include(clinic_urls.reception_urls)),
    path("staff/", include(clinic_urls.staff_urls)),
    path("questions/", include(clinic_urls.question_urls)),
    path("reviews/", include(clinic_urls.review_urls)),
    path("", include(clinic_urls.urlpatterns)),
]
