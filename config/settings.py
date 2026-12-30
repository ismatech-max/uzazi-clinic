import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "change-me-in-production-env")

# 1. ZIMA DEBUG ILI MFUMO UWE SALAMA MTANDAONI (Usibadilishe, iache False)
DEBUG = False

# 2. WEKA JINA LAKO LA PYTHONANYWHERE HAPA
ALLOWED_HOSTS = [
    "127.0.0.1",
    "localhost",
    "jinalako.pythonanywhere.com",
]

CSRF_TRUSTED_ORIGINS = [
    "https://jinalako.pythonanywhere.com",
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "clinic",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

LANGUAGE_CODE = "sw"
TIME_ZONE = "Africa/Dar_es_Salaam"
USE_I18N = True
USE_TZ = True

# 3. MIPANGILIO KAMILI YA STATIC FILES KWA AJILI YA CLOUD
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "reception_dashboard"
LOGOUT_REDIRECT_URL = "login"

NEXTSMS_USER = os.getenv("NEXTSMS_USER") or os.getenv("NEXTSMS_USERNAME", "")
NEXTSMS_PASSWORD = os.getenv("NEXTSMS_PASSWORD", "")
NEXTSMS_SENDER_ID = os.getenv("NEXTSMS_SENDER_ID", "UZAZI CARE")