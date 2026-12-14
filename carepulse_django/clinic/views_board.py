import hashlib
import logging
import secrets
from time import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .access import get_visit, roles_required
from .forms import AnswerForm, FollowUpForm, QuestionEditForm, QuestionForm, ReviewForm
from .mail import send_clinic_email
from .models import Answer, Doctor, FollowUp, Question, Review, Specialty

logger = logging.getLogger(__name__)


def guest_owner(request, create=False):
    token = request.session.get("question_owner")
    if create and not token:
        token = request.session["question_owner"] = secrets.token_hex(32)
    return hashlib.sha256(token.encode()).hexdigest() if token else None


def owned_questions(request):
    if request.user.is_authenticated and request.user.role == "patient":
        return Question.objects.filter(owner=request.user)
    if not request.user.is_authenticated:
        owner = guest_owner(request)
        if owner:
            return Question.objects.filter(owner_guest_hash=owner)
    return Question.objects.none()


def visible_questions(request):
    role = request.user.role if request.user.is_authenticated else "guest"
    questions = Question.objects.all()
    if role == "admin":
        return questions
    if role == "doctor":
        doctor = get_object_or_404(Doctor, user=request.user)
        return questions.filter(specialty=doctor.specialty, status="approved")
    return questions.filter(Q(status="approved") | Q(pk__in=owned_questions(request)))


def questions(request):
    """List anonymous questions, with an optional private view for their author."""
    role = request.user.role if request.user.is_authenticated else "guest"
    mine = request.GET.get("mine") == "1"
    query = request.GET.get("q", "").strip()[:100]
    specialty = request.GET.get("specialty", "")
    rows = owned_questions(request) if mine else visible_questions(request)
    if not mine and role not in {"doctor", "admin"}:
        rows = rows.filter(status="approved")
    if specialty.isdecimal() and len(specialty) <= 18:
        rows = rows.filter(specialty_id=int(specialty))
    if query:
        rows = rows.filter(Q(title__icontains=query) | Q(details__icontains=query))
    return render(request, "clinic/questions.html", {
        "page": Paginator(
            rows.select_related("specialty").annotate(answer_count=Count("answers")).order_by("-id"), 10,
        ).get_page(request.GET.get("page")),
        "mine": mine, "q": query, "selected_specialty": specialty, "specialties": Specialty.objects.all(),
    })


def ask_question(request):
    """Accept an anonymous question and create ownership privately for follow-ups."""
    if request.user.is_authenticated and request.user.role != "patient":
        raise PermissionDenied
    form = QuestionForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["website"] or time() - request.session.get("last_question", 0) < 120:
            form.add_error(None, "Please wait before submitting another question.")
        else:
            question = form.save(commit=False)
            if request.user.is_authenticated:
                question.owner = request.user
            else:
                question.owner_guest_hash = guest_owner(request, create=True)
            question.save()
            request.session["last_question"] = time()
            messages.success(request, "Question submitted for moderation.")
            return redirect(reverse("questions") + "?mine=1")
    return render(request, "clinic/form_page.html", {"title": "Ask a doctor anonymously", "form": form,
                                                     "submit": "Submit question"})


def question_thread(request, pk):
    """Show one visible question and its replies in chronological order."""
    question = get_object_or_404(visible_questions(request).select_related("specialty"), pk=pk)
    role = request.user.role if request.user.is_authenticated else "guest"
    can_reply = role == "doctor" and question.status == "approved"
    owner = owned_questions(request).filter(pk=pk).exists()
    answers = question.answers.select_related("doctor__user")
    can_follow = owner and question.status == "approved" and answers.exists()
    action = request.POST.get("action") if request.method == "POST" else None
    reply = AnswerForm(request.POST if action == "reply" else None)
    follow = FollowUpForm(request.POST if action == "follow" else None)
    if action == "reply":
        if not can_reply:
            raise PermissionDenied
        if reply.is_valid():
            with transaction.atomic():
                question.refresh_from_db()
                if question.status != "approved":
                    reply.add_error(None, "This question is no longer published.")
                else:
                    answer = reply.save(commit=False)
                    answer.question, answer.doctor = question, request.user.doctor
                    answer.save()
                    if question.notification_email:
                        try:
                            transaction.on_commit(lambda: notify_answer(question), robust=True)
                        except Exception:
                            logger.warning("Question notification could not be queued for %s", pk)
                    messages.success(request, "Your reply was posted.")
                    return redirect("question_thread", pk)
    if action == "follow":
        if not can_follow:
            raise PermissionDenied
        if follow.is_valid():
            if follow.cleaned_data["website"] or time() - request.session.get("last_followup", 0) < 10:
                follow.add_error(None, "Wait a few seconds before posting another follow-up.")
            else:
                with transaction.atomic():
                    question.refresh_from_db()
                    if question.status != "approved" or not question.answers.exists():
                        follow.add_error(None, "The question is no longer available for follow-ups.")
                    else:
                        row = follow.save(commit=False)
                        row.question = question
                        row.save()
                        request.session["last_followup"] = time()
                        messages.success(request, "Your follow-up was posted.")
                        return redirect("question_thread", pk)
    followups = question.followups.all() if role == "admin" else question.followups.filter(status="approved")
    thread = sorted(
        [(row, "answer") for row in answers] + [(row, "follow") for row in followups],
        key=lambda item: (item[0].created_at, item[0].pk),
    )
    return render(request, "clinic/question_thread.html", {
        "question": question, "thread": thread,
        "reply_form": reply if can_reply else None, "follow_form": follow if can_follow else None,
    })


def notify_answer(question):
    """Send the optional reply alert without including the question's private details."""
    link = settings.APP_URL + reverse("question_thread", args=[question.pk])
    try:
        send_clinic_email(question.notification_email, {
            "subject": "Your CarePulse question has a reply",
            "summary": "A doctor replied to your anonymous question.",
            "guidance": "Open the question thread to read the reply and post a follow-up.",
            "button": "Read the reply",
            "url": link,
        })
    except Exception:
        logger.warning("CarePulse could not send a question reply email for question %s", question.pk)


@roles_required("admin")
def moderate_question(request, pk):
    """Approve, reject, edit, or delete a question as administrator."""
    question = get_object_or_404(Question, pk=pk)
    data = request.POST if request.method == "POST" else None
    action = request.POST.get("action") if data is not None else None
    form = QuestionEditForm(data if action == "edit" else None, instance=question)
    if action == "delete":
        question.delete()
        messages.success(request, "Question deleted.")
        return redirect("questions")
    if action in {"approved", "rejected"}:
        question.status = action
        question.save(update_fields=["status"])
        messages.success(request, "Question moderation updated.")
        return redirect("question_thread", pk)
    if action == "edit" and form.is_valid():
        form.save()
        return redirect("question_thread", pk)
    return render(request, "clinic/moderate_form.html", {
        "form": form, "title": "Moderate question", "back": reverse("question_thread", args=[pk]), "moderate": True,
    })


@roles_required("admin")
def moderate_reply(request, pk, kind):
    """Edit or remove a doctor's reply, or publish or hide a patient follow-up."""
    if kind == "follow":
        row = get_object_or_404(FollowUp, pk=pk)
    elif kind == "answer":
        row = get_object_or_404(Answer, pk=pk)
    else:
        from django.http import Http404
        raise Http404
    data = request.POST if request.method == "POST" else None
    action = request.POST.get("action") if data is not None else None
    form = AnswerForm(data if action == "edit" else None, instance=row) if kind == "answer" else None
    back = reverse("question_thread", args=[row.question_id])
    if action == "delete" and kind == "answer":
        row.delete()
        return redirect(back)
    if action in {"approved", "rejected"} and kind == "follow":
        row.status = action
        row.save(update_fields=["status"])
        return redirect(back)
    if action == "edit" and form and form.is_valid():
        form.save()
        return redirect(back)
    return render(request, "clinic/moderate_form.html", {
        "form": form, "title": "Moderate reply", "back": back, "moderate": kind == "follow", "deletable": kind == "answer",
    })


def reviews(request):
    """Display published reviews, a doctor's own reviews, or the moderation queue."""
    role = request.user.role if request.user.is_authenticated else "guest"
    rows = Review.objects.select_related("doctor__user", "patient")
    if role != "admin":
        rows = rows.filter(status="approved")
    if role == "doctor":
        rows = rows.filter(doctor__user=request.user)
    doctor_id, rating = request.GET.get("doctor", ""), request.GET.get("rating", "")
    if doctor_id.isdecimal() and len(doctor_id) <= 18:
        rows = rows.filter(doctor_id=int(doctor_id))
    if rating in {"1", "2", "3", "4", "5"}:
        rows = rows.filter(rating=int(rating))
    return render(request, "clinic/reviews.html", {
        "page": Paginator(rows, 12).get_page(request.GET.get("page")), "doctors": Doctor.objects.select_related("user"),
        "selected_doctor": doctor_id, "selected_rating": rating,
    })


@roles_required("patient")
def submit_review(request, pk):
    """Allow one moderated review for each completed visit its patient still owns."""
    visit = get_visit(request.user, pk)
    if visit.status != "completed" or hasattr(visit, "review"):
        messages.error(request, "Only completed visits without a review can be reviewed.")
        return redirect("appointment_slip", pk)
    form = ReviewForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        review = form.save(commit=False)
        review.patient, review.doctor, review.appointment = request.user, visit.doctor, visit
        try:
            review.save()
        except IntegrityError:
            form.add_error(None, "A review already exists for this visit.")
        else:
            messages.success(request, "Review submitted for moderation.")
            return redirect("appointment_slip", pk)
    return render(request, "clinic/form_page.html", {"title": f"Review your visit with {visit.doctor.user}",
                                                     "form": form, "submit": "Submit review"})


@roles_required("admin")
@require_POST
def moderate_review(request, pk):
    """Publish, hide, or delete a patient review."""
    review = get_object_or_404(Review, pk=pk)
    action = request.POST.get("action")
    if action == "delete":
        review.delete()
    elif action in {"approved", "hidden"}:
        review.status = action
        review.save(update_fields=["status"])
    else:
        messages.error(request, "Choose a valid moderation action.")
        return redirect("reviews")
    messages.success(request, "Review moderation updated.")
    return redirect("reviews")
