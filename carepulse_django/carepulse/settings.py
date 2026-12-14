import os
from email.utils import formataddr
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / ".env", encoding="utf-8-sig")


def env(name, default=""):
    return os.environ.get(name) or default


DEBUG = env("APP_ENV", "development") != "production"
SECRET_KEY = env("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY for production.")
    SECRET_KEY = "django-insecure-local-carepulse-development-key"

ALLOWED_HOSTS = [host.strip() for host in env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")]
APP_URL = env("DJANGO_APP_URL", "http://127.0.0.1:8000").rstrip("/")
if not DEBUG and not APP_URL.startswith("https://"):
    raise ImproperlyConfigured("Set DJANGO_APP_URL to the clinic's HTTPS URL.")

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "clinic",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "clinic.access.private_pages",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "carepulse.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "clinic.context.navigation",
    ]},
}]
WSGI_APPLICATION = "carepulse.wsgi.application"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": env("CARE_PULSE_SQLITE_FILE", BASE_DIR / "db.sqlite3"),
    # Reserve the writer before checking availability and writing a booking.
    "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
}}

AUTH_USER_MODEL = "clinic.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "workspace"
LOGOUT_REDIRECT_URL = "home"
LANGUAGE_CODE = "en"
TIME_ZONE = env("CLINIC_TIMEZONE", "Asia/Karachi")
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
SECURE_SSL_REDIRECT = not DEBUG
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
SECURE_REFERRER_POLICY = "same-origin"

USE_SMTP = env("DJANGO_EMAIL_MODE") == "smtp"
EMAIL_BACKEND = (
    "django.core.mail.backends.smtp.EmailBackend"
    if USE_SMTP
    else "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = env("SMTP_HOST", "localhost")
EMAIL_PORT = int(env("SMTP_PORT", "587"))
EMAIL_HOST_USER = env("SMTP_USER")
EMAIL_HOST_PASSWORD = env("SMTP_PASS")
EMAIL_USE_TLS = env("SMTP_SECURE", "tls").lower() in {"tls", "starttls"}
EMAIL_USE_SSL = env("SMTP_SECURE").lower() == "ssl"
EMAIL_TIMEOUT = 15
DEFAULT_FROM_EMAIL = formataddr((
    env("SMTP_FROM_NAME", "CarePulse Clinic"),
    env("SMTP_FROM", "reception@carepulse.example") if USE_SMTP else "reception@carepulse.example",
))

STRIPE_SECRET_KEY = env("STRIPE_SECRET_KEY")
STRIPE_WEBHOOK_SECRET = env("STRIPE_WEBHOOK_SECRET")
STRIPE_ENABLED = env("DJANGO_STRIPE_ENABLED") == "1" and bool(STRIPE_SECRET_KEY and STRIPE_WEBHOOK_SECRET)
CLOUDINARY_CONFIG = {
    "cloud_name": env("CLOUDINARY_CLOUD_NAME", env("cloudname")),
    "api_key": env("CLOUDINARY_API_KEY", env("cloudinary_api_key")),
    "api_secret": env("CLOUDINARY_API_SECRET", env("cloudinary_api_secret")),
}
CLOUDINARY_ENABLED = env("DJANGO_CLOUDINARY_ENABLED") == "1" and all(CLOUDINARY_CONFIG.values())
JITSI_URL = env("JITSI_URL", "https://meet.jit.si").rstrip("/")
