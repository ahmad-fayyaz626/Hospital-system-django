# CarePulse developer guide

Follow the [Windows and Ubuntu setup instructions](../README.md) to install dependencies, create the root `.env`, and load the demo accounts. The commands below assume the working directory is `carepulse_django`.

## Integrations

- **Email.** CarePulse sends branded HTML appointment confirmations, reschedules, cancellations, reminders, review invitations, and question-reply notifications with plain-text versions. Local email goes to the terminal by default. For inbox delivery, set `DJANGO_EMAIL_MODE=smtp`, configure the existing `SMTP_*` variables, and set `DJANGO_APP_URL` to the address patients use to reach CarePulse. The appointment slip shows the email processing status. Clinic operations includes appointment reminders and failed-send retry. Run `manage.py send_clinic_mail` to process pending mail after a restart.
- **Stripe.** Set `DJANGO_STRIPE_ENABLED=1` with a Stripe test API key, the matching webhook signing secret, and the browser base URL in `DJANGO_APP_URL`. Use Stripe CLI locally with `stripe listen --forward-to http://127.0.0.1:8000/integrations/stripe/webhook/` and use the signing secret it prints for that listener. Configure the production endpoint for `checkout.session.completed`, `checkout.session.expired`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `payment_intent.payment_failed`, `refund.created`, `refund.updated`, and `refund.failed`. Checkout sends Stripe an opaque reference and the charge amount. Django confirms the visit after Stripe verifies payment. Run `manage.py reconcile_payments` to recover after provider or webhook outages. [Stripe Checkout fulfillment](https://docs.stripe.com/checkout/fulfillment.md?ui=full-page)
- **Cloudinary.** Set `DJANGO_CLOUDINARY_ENABLED=1` and the three `CLOUDINARY_*` variables. Django also recognizes the previous `cloudname`, `cloudinary_api_key`, and `cloudinary_api_secret` names. Doctor photos support JPEG, PNG, or WebP up to 2 MB. [Cloudinary Python upload](https://cloudinary.com/documentation/django_image_and_video_upload)
- **Video.** Doctors can turn **Offer video visits** on or off in **My profile → Consultation settings**. Turning it on requires a video fee. Video visits use the doctor's published booking hours and require online payment. Confirmed video visits receive a Jitsi room link. The patient can check in on the clinic-local appointment date. Set `JITSI_URL` to use a clinic-managed Jitsi service.

## Feature map

The project’s route groups are in `carepulse/urls.py`. Each route’s view is named in `clinic/urls.py`. Templates below are relative to `clinic/templates/clinic/`.

| Feature | URL | View | Form or model | Template |
| --- | --- | --- | --- | --- |
| Directory and public doctor profiles | `/`, `/doctors/<id>/` | `views_public.home`, `DoctorDetail` | `DirectoryFilters`, `Doctor`, `Specialty` | `home.html`, `doctor_detail.html`, `parts/doctor_card.html` |
| Sign-in, signup, profile and password | `/account/login/`, `/account/signup/`, `/account/profile/` | Django `LoginView`, `views_public.signup`, `profile` | `LoginForm`, `AccountForm`, `ProfileForm`, Django `PasswordChangeForm` | `login.html`, `form_page.html`, `profile.html` |
| Booking, slot lookup, slips and history | `/appointments/book/`, `/appointments/slots/`, `/appointments/<id>/`, `/appointments/` | `views_visits.book_appointment`, `slots`, `appointment_slip`, `patient_dashboard` | `BookingForm`, `Appointment`, `WeeklySlot`, `DateSchedule` | `booking.html`, `slip.html`, `patient_dashboard.html` |
| Checkout, cancellation and refunds | `/appointments/payment/<reference>/`, `/appointments/<id>/cancel/`, `/integrations/stripe/webhook/` | `views_visits.payment_status`, `cancel_appointment`, `stripe_webhook` | `PaymentAttempt`, `Appointment` | `payment_status.html`, `slip.html` |
| Live queue and consultations | `/queue/status/`, `/queue/check-in/`, `/queue/<id>/attendance/`, `/doctor/` | `views_visits.queue_status`, `check_in`, `correct_attendance`, `doctor_dashboard`, `start_consultation`, `complete_consultation` | `TokenForm`, `NotesForm`, `Appointment`, `QueueEvent` | `doctor_dashboard.html`, `reception.html`, `form_page.html` |
| Hours, leave and rescheduling | `/doctor/hours/`, `/staff/doctors/<id>/hours/`, `/appointments/<id>/reschedule/` | `views_staff.doctor_schedule`, `views_visits.reschedule_visit` | `WeeklyForm`, `DateScheduleForm`, `ChangeTimeForm` | `schedule.html`, `form_page.html` |
| Phone and walk-in bookings, rebooking, fee collection | `/front-desk/`, `/front-desk/rebook/<id>/`, `/queue/<id>/collect/` | `views_staff.reception`, `views_visits.collect_fee` | `DeskBookingForm`, `PhonePatientForm`, `Appointment` | `reception.html`, `parts/booking_form.html` |
| Clinic administration and photos | `/staff/`, `/staff/doctors/` routes, `/staff/specialties/`, `/staff/patients/`, `/staff/receptionists/add/` | `views_staff.operations`, `edit_doctor`, `delete_doctor`, `doctor_timing`, `specialties`, `patients`, `remove_patient`, `add_receptionist` | `DoctorForm`, `AccountForm`, `TimingForm`, `SpecialtyForm` | `operations.html`, `doctor_form.html`, `specialties.html`, `patients.html` |
| Email reminders and delivery activity | `/staff/reminders/` | `views_staff.reminders`, `mail.deliver_visit_email` | `EmailLog`, `Appointment` | `reminders.html` |
| Anonymous Q&A and moderation | `/questions/`, `/questions/ask/`, `/questions/<id>/` and moderation routes | `views_board.questions`, `ask_question`, `question_thread`, `moderate_question`, `moderate_reply` | `QuestionForm`, `AnswerForm`, `FollowUpForm`, `QuestionEditForm` | `questions.html`, `question_thread.html`, `moderate_form.html` |
| Reviews and publication | `/reviews/`, `/reviews/visit/<id>/`, `/reviews/<id>/moderate/` | `views_board.reviews`, `submit_review`, `moderate_review` | `ReviewForm`, `Review` | `reviews.html`, `form_page.html` |

## Walk through one booking

1. Sign in as the demo patient. From the home page, open a doctor card and choose **Book visit**. The named `book_appointment` route in `clinic/urls.py` calls `book_appointment()` in `clinic/views_visits.py`.
2. The GET loads the selected doctor and date, then calls `available_times()` from `clinic/booking.py`. The view renders `booking.html`. When you change the doctor or date, `clinic/static/clinic/js/clinic.js` refreshes the selector using the `slots()` view. **Load available times** works with JavaScript disabled.
3. For an in-clinic booking, choose a time and **Pay at reception**. On POST, `BookingForm` in `clinic/forms.py` checks the submitted fields and the view calls `create_booking()`.
4. `create_booking()` rechecks published hours, both parties’ bookings, and active Checkout holds inside a SQLite write transaction. It saves a booked `Appointment` in SQLite, then queues the confirmation email. The view redirects to the appointment slip, where the token, payment status, and cancellation action appear. [Django SQLite transaction modes](https://docs.djangoproject.com/en/5.2/ref/databases/#transactions-behavior)

## Interface changes

| Change | Usability problem addressed |
| --- | --- |
| New consultation image, clearer hero heading and booking action, and the existing search form integrated into the hero | Patients can see where to start and search without scrolling past an introduction. |
| Specialty rail, concern shortcuts, and doctor cards showing fees and openings | Patients can compare doctors and find a relevant specialty or date with fewer clicks. |
| Shared workspace navigation and current-page markers | Doctors and staff can move between their tools without using the account menu for every page. |
| Server-rendered field errors, refreshed time choices, and separate visit and payment labels | Patients can tell which field to correct and whether a booked visit still needs payment. |
| Stacked history rows on phones and a printable appointment slip | Statuses and actions remain readable on small screens, and the printed slip keeps the token prominent. |

## Rules and differences

- A patient who cancels at least two hours before the scheduled start qualifies for a full Stripe refund, including at the two-hour mark. The slot is released when cancellation is saved. The slip shows the pending or completed refund. Staff cancellations retain the PHP rebooking or clinic-handling flow. Late patient cancellations and in-person payments require clinic handling if a refund is requested. [Stripe refunds](https://docs.stripe.com/api/refunds/create)
- The PHP doctor UI and controller allowed the first checked-in visit to start early, even though its README said to wait until the booked time. Django preserves the earlier start option and orders checked-in visits by booked time, arrival time, and ID. Its displayed estimate respects scheduled gaps and uses the original default or historical consultation range.
- The front desk can open slips for operational use. Consultation notes and video room links are available only to the patient, assigned doctor, and administrator. Paid active records are guarded against destructive history actions, and paid replacements carry their existing payment forward.
- The PHP social links were placeholders. The shared footer keeps the original navigation and clearly labeled sample contact details.

## Verification

Run `python manage.py test clinic` for Django workflow and integration tests. These use a separate database with in-memory email and simulated provider responses.

For browser and concurrency tests, install Node.js, Chrome and `playwright-core` (for example, `npm install --no-save --package-lock=false playwright-core`). Run `python browser_tests.py` from this directory. It creates a temporary SQLite database with demo users and disables external delivery. Set `CLINIC_SCREENSHOTS` to a local directory to save desktop, tablet and mobile screenshots.

A real Stripe test key verified PKR Checkout creation, retrieval, and expiry through Django. A hosted test-card payment returned to Django, confirmed an appointment, and displayed a successful refund after cancellation. A separate Stripe test PaymentIntent and signed local Checkout event verified that two cancellation submissions created one full refund. Webhook signatures and delivery retries were exercised locally. Stripe live-mode payments and delivery from a publicly deployed webhook were outside the test scope. Cloudinary used the configured account's real credentials for a synthetic image uploaded and removed through the admin doctor form. Django generated and displayed a Jitsi link during testing. A two-participant video call was outside the test scope.
