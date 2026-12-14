# CarePulse Clinic

CarePulse is a clinic management app built with Django 5.2, SQLite, Django templates, CSS, and JavaScript. Patients book appointments, receptionists manage check-in and fees, doctors complete consultations, and administrators manage staff and patient reminders.

**Start here** · [Windows](#windows-setup) · [Ubuntu](#ubuntu-setup) · [Demo accounts](#demo-accounts) · [Configuration](#configuration) · [Troubleshooting](#troubleshooting)

## Before you start

Choose the instructions for your operating system. The local demo works with Python and Git. SQLite comes with Python, and the app includes its frontend assets. You can try in-clinic appointments without configuring Stripe, SMTP, Cloudinary, or Node.js.

The commands below use a virtual environment named `.venv` and call its Python executable directly. After cloning, **stay in the repository root** for all commands in this README.

```text
Hospital-system-django/
├── README.md
├── .env.example           # Configuration template included in Git
├── .env                   # Your local copy, ignored by Git
├── .venv/                 # Created during setup
└── carepulse_django/
    ├── manage.py
    ├── requirements.txt
    ├── carepulse/         # Django settings and routing
    └── clinic/            # Models, views, templates, static files and tests
```

> **Choose your starting data.** The default instructions load fictional patients, doctors, and appointments. For an empty clinic, use the alternative administrator command in step 3 instead of `seed_demo`. Keep the demo accounts on a local machine.

## Windows setup

### 1. Install prerequisites and clone

Install [Git for Windows](https://git-scm.com/download/win) and [Python for Windows](https://www.python.org/downloads/windows/) with the Python launcher. The examples use Python 3.12. Open a new **PowerShell** window in the folder where you want the project.

```powershell
git --version
py -3.12 --version
git clone https://github.com/ahmad-fayyaz626/Hospital-system-django.git
Set-Location Hospital-system-django
```

If you have Python 3.11, replace `py -3.12` with `py -3.11`. If you downloaded the ZIP, extract it and open PowerShell in the folder containing `.env.example`. Continue with step 2.

### 2. Create the environment and install dependencies

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r carepulse_django\requirements.txt
.\.venv\Scripts\python.exe carepulse_django\manage.py check
.\.venv\Scripts\python.exe carepulse_django\manage.py migrate
```

### 3. Choose one data option

For the local demo, run this command once.

```powershell
.\.venv\Scripts\python.exe carepulse_django\manage.py seed_demo
```

For an empty clinic, skip the command above and create your administrator account.

```powershell
.\.venv\Scripts\python.exe carepulse_django\manage.py createsuperuser
```

### 4. Start the server

```powershell
.\.venv\Scripts\python.exe carepulse_django\manage.py runserver
```

Open [CarePulse](http://127.0.0.1:8000/) and continue to [Demo accounts](#demo-accounts). Keep PowerShell open while using the app. Press **Ctrl+C** to stop it.

## Ubuntu setup

### 1. Install prerequisites and clone

These commands target Ubuntu 24.04 LTS with Python 3.12. Open a terminal in the directory where you want the project.

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip
python3 --version
git clone https://github.com/ahmad-fayyaz626/Hospital-system-django.git
cd Hospital-system-django
```

If you downloaded the ZIP, extract it and open a terminal in the folder containing `.env.example`. Continue with step 2.

### 2. Create the environment and install dependencies

```bash
cp -n .env.example .env
python3 -m venv .venv
.venv/bin/python -m pip install -r carepulse_django/requirements.txt
.venv/bin/python carepulse_django/manage.py check
.venv/bin/python carepulse_django/manage.py migrate
```

### 3. Choose one data option

For the local demo, run this command once.

```bash
.venv/bin/python carepulse_django/manage.py seed_demo
```

For an empty clinic, skip the command above and create your administrator account.

```bash
.venv/bin/python carepulse_django/manage.py createsuperuser
```

### 4. Start the server

```bash
.venv/bin/python carepulse_django/manage.py runserver
```

Open [CarePulse](http://127.0.0.1:8000/). Keep the terminal open while using the app. Press **Ctrl+C** to stop it.

## Demo accounts

Use the [shared sign-in page](http://127.0.0.1:8000/account/login/). Each account opens its own workspace. All accounts created by `seed_demo` use the password **`CarePulseDemo!2026`**.

| Role | Email | Workspace |
| --- | --- | --- |
| Patient | `patient@carepulse.example` | [My appointments](http://127.0.0.1:8000/appointments/) |
| Doctor | `doctor@carepulse.example` | [Doctor dashboard](http://127.0.0.1:8000/doctor/) |
| Receptionist | `reception@carepulse.example` | [Front desk](http://127.0.0.1:8000/front-desk/) |
| Administrator | `admin@carepulse.example` | [Clinic operations](http://127.0.0.1:8000/staff/) |

Use separate browser profiles for simultaneous sessions. Tabs in the same profile share a login. The demo administrator also has access to [Django administration](http://127.0.0.1:8000/django-admin/).

If you chose an empty clinic, sign in with the administrator account you created. In **Clinic operations**, add a specialty, create a doctor, and publish booking hours. Patients can then [create an account](http://127.0.0.1:8000/account/signup/) and book a visit.

## Try a visit

1. **Book as a patient.** Find Dr. Sara Khan, choose a future appointment, select **Pay at reception**, and copy the token from the appointment slip.
2. **Check in at reception.** On the appointment date, enter the token at the front desk. Check-in follows the clinic time zone.
3. **Complete a consultation.** Sign in as the doctor, start the first waiting visit, save notes, and complete it. The demo includes checked-in patients so you can try this step immediately.
4. **Read the notes.** Sign in as the patient whose visit you completed. For the seeded queue, Noor Hassan uses `patient2@carepulse.example` and Mina Khan uses `patient3@carepulse.example`. Open the completed slip to read the notes or submit a review.

## Configuration

Django reads `.env` from the repository root. Step 2 creates it from [`.env.example`](.env.example). The example contains development defaults and blank credentials. Existing shell variables take precedence. Restart the server after editing `.env`.

| Setting | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | Enables local development settings |
| `DJANGO_APP_URL` | `http://127.0.0.1:8000` | Base URL for email links and Stripe redirects |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated hostnames |
| `CLINIC_TIMEZONE` | `Asia/Karachi` | Appointment dates, availability, and check-in |
| `CARE_PULSE_SQLITE_FILE` | Blank | Uses `carepulse_django/db.sqlite3` unless you supply an absolute path |

### Email and reminders

The default `DJANGO_EMAIL_MODE=console` prints previews in the server terminal. For inbox delivery, set `DJANGO_EMAIL_MODE=smtp` and fill in `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURE`, `SMTP_USER`, `SMTP_PASS`, and `SMTP_FROM` using your provider's settings. Use a test patient with an email address you control. The demo addresses are fictional.

As the administrator, open [Email reminders](http://127.0.0.1:8000/staff/reminders/). Search upcoming visits by patient name, phone, or email, or filter by appointment date. Choose **Send reminder** for one appointment or select several and choose **Send selected reminders**. Each recipient gets a separate email. Check **Email delivery activity** for failures and retries.

### Optional services

| Service | Setup |
| --- | --- |
| Stripe Checkout | Set `DJANGO_STRIPE_ENABLED=1`, add a test `STRIPE_SECRET_KEY`, and set `STRIPE_WEBHOOK_SECRET` to the signing secret from your local listener. |
| Cloudinary | Set `DJANGO_CLOUDINARY_ENABLED=1` and fill in `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, and `CLOUDINARY_API_SECRET` for doctor portraits. |
| Video visits | Configure Stripe, then enable **Offer video visits** and set a video fee in the doctor's profile. `JITSI_URL` defaults to `https://meet.jit.si`. |

For local Stripe testing, run the authenticated Stripe CLI in a second terminal and keep it running.

```bash
stripe listen --forward-to http://127.0.0.1:8000/integrations/stripe/webhook/
```

See the [developer guide](carepulse_django/README.md#integrations) for webhook events, email retries, payment reconciliation, and the route and model map.

## Restart, update, and test

**Restart** by opening the repository root and repeating step 4 for your operating system. Your SQLite database persists between runs.

**Update** a Git checkout with `git pull --ff-only`, then repeat the dependency installation, `check`, and `migrate` commands from step 2. Keep your existing `.env` and database.

**Run the Django tests** from the repository root. Django creates a separate test database.

```powershell
# Windows PowerShell
.\.venv\Scripts\python.exe carepulse_django\manage.py test clinic
```

```bash
# Ubuntu
.venv/bin/python carepulse_django/manage.py test clinic
```

The [browser and concurrency tests](carepulse_django/README.md#verification) additionally require Node.js, Chrome, and `playwright-core`.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Windows cannot find `py` | Run `python --version`. If it points to the intended Python installation, replace `py -3.12` with `python`. |
| Ubuntu cannot create the virtual environment | Install `python3-venv` for the Python interpreter you are using and repeat step 2. |
| Python cannot find Django or `manage.py` | Confirm that your current folder contains both `.venv` and `carepulse_django`. Use the Python executable shown in your operating system's instructions. |
| The database reports a missing table | Run the `migrate` command from step 2. |
| The directory is empty | Load the demo data on a fresh development database or add doctors through Clinic operations. |
| Today's slots are missing | Check the clinic time zone, published hours, and leave dates. Past and reserved times are excluded. |
| Port 8000 is in use | Append `8001` to the runserver command. Update `DJANGO_APP_URL` and any webhook forwarding URL to use the same port. |
| No email arrives | Check the delivery activity and server terminal. Console mode prints local previews. Verify the SMTP settings and recipient address for inbox delivery. |

## Before deployment

The setup above uses Django's development server. Keep demo accounts, credentials, database files, and real patient data out of published examples. Use a separate production database, a unique `DJANGO_SECRET_KEY`, `APP_ENV=production`, the correct `DJANGO_ALLOWED_HOSTS`, and an HTTPS `DJANGO_APP_URL`. Replace the sample clinic contact details. Configure a production WSGI server, static file serving, backups, and access controls. Run Django's `check --deploy` against the deployment settings.
