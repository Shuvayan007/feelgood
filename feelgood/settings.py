import os
from pathlib import Path
from datetime import timedelta

from dotenv import load_dotenv

# Load the environment variables from the .env file
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.environ.get(
    'DJANGO_SECRET_KEY',
    'django-insecure-dev-only-change-in-production-abc123xyz'
)

DEBUG = os.environ.get('DJANGO_DEBUG', 'True').lower() == 'true'

ALLOWED_HOSTS = os.environ.get(
    'DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1'
).split(',')


def env_flag(name, default):
    return os.environ.get(name, str(default)).strip().lower() == 'true'


# Transport and cookies. Cookies travel only over HTTPS once DEBUG is off (override with
# SESSION_COOKIE_SECURE / CSRF_COOKIE_SECURE=false for a plain-HTTP test deployment).
# CSRF_COOKIE_HTTPONLY stays False on purpose: the page scripts read the token from it.
SESSION_COOKIE_SECURE = env_flag('SESSION_COOKIE_SECURE', not DEBUG)
CSRF_COOKIE_SECURE = env_flag('CSRF_COOKIE_SECURE', not DEBUG)
SECURE_SSL_REDIRECT = env_flag('SECURE_SSL_REDIRECT', False)
SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS', '0'))
if env_flag('TRUST_PROXY_SSL_HEADER', False):
    # Only behind a proxy that sets and strips this header (for example Azure App Service).
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# The largest request body accepted, in bytes (see core/middleware.py). Chat messages and
# questionnaire answers are limited far below this by their own rules.
REQUEST_MAX_BYTES = int(os.environ.get('REQUEST_MAX_BYTES', 256 * 1024))
DATA_UPLOAD_MAX_MEMORY_SIZE = REQUEST_MAX_BYTES

# Set to true only when the responsible owner has completed the legal and privacy review of
# processing users' wellness and health information (docs/privacy-and-operations.md). It
# changes nothing at runtime: `manage.py check --deploy` reports until it is set.
PRIVACY_REVIEW_COMPLETED = env_flag('PRIVACY_REVIEW_COMPLETED', False)


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Third-party
    'rest_framework',
    'corsheaders',
    # Local apps
    'core',
    'mentor',
    'goals',
    'habits',
    'finance',
    'wellness',
    'memory',
    'onboarding',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Before anything reads a request body: see core/middleware.py.
    'core.middleware.RequestSizeLimitMiddleware',
    'core.middleware.NoStoreMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    # After authentication: decides what a signed-in user who has not finished onboarding
    # may reach. See onboarding/access.py.
    'onboarding.middleware.OnboardingAccessMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'feelgood.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'onboarding.context_processors.onboarding',
            ],
        },
    },
]

WSGI_APPLICATION = 'feelgood.wsgi.application'

# Without the provider's credentials, so that no test can reach a real model.
TEST_RUNNER = 'core.runner.OfflineRunner'


# Database — SQLite for development, PostgreSQL for production
DATABASES = {
    'default': {
        'ENGINE': os.environ.get('DB_ENGINE', 'django.db.backends.sqlite3'),
        'NAME': os.environ.get('DB_NAME', BASE_DIR / 'db.sqlite3'),
        'USER': os.environ.get('DB_USER', ''),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', ''),
        'PORT': os.environ.get('DB_PORT', ''),
    }
}


AUTH_USER_MODEL = 'core.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True


STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# Django REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
}

# JWT
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=15),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
}

# CORS
CORS_ALLOWED_ORIGINS = os.environ.get(
    'CORS_ALLOWED_ORIGINS', 'http://localhost:3000'
).split(',')

# Azure OpenAI
# The light model: talking with the mentor, reading onboarding replies, memory and summaries.
AZURE_OPENAI_ENDPOINT = os.environ.get('AZURE_OPENAI_ENDPOINT', '')
AZURE_OPENAI_API_KEY = os.environ.get('AZURE_OPENAI_API_KEY', '')
AZURE_OPENAI_DEPLOYMENT = os.environ.get('AZURE_OPENAI_DEPLOYMENT', 'gpt-4o')
AZURE_OPENAI_API_VERSION = os.environ.get('AZURE_OPENAI_API_VERSION', '2024-08-01-preview')
# Default seconds to wait for the provider when a caller does not choose its own timeout.
LLM_TIMEOUT_SECONDS = float(os.environ.get('LLM_TIMEOUT_SECONDS', '20'))

# The heavy model: plans the weeks of exercise and meals (docs/wellness.md section 2). Set the
# name of your deployment, which Azure may not let you call after the model itself. That is all
# it needs in the same Azure resource as the light model; give it an endpoint and a key of its own
# when it is in another. An empty name switches it off, and the built-in planner makes the weeks.
AZURE_OPENAI_HEAVY_DEPLOYMENT = os.environ.get('AZURE_OPENAI_HEAVY_DEPLOYMENT', 'gpt-6.2-astra')
AZURE_OPENAI_HEAVY_ENDPOINT = os.environ.get('AZURE_OPENAI_HEAVY_ENDPOINT', '')
AZURE_OPENAI_HEAVY_API_KEY = os.environ.get('AZURE_OPENAI_HEAVY_API_KEY', '')
# low, medium, high or xhigh: more thinking takes longer and costs more. Empty: its own default.
AZURE_OPENAI_HEAVY_REASONING_EFFORT = os.environ.get('AZURE_OPENAI_HEAVY_REASONING_EFFORT', '')
AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS = float(os.environ.get('AZURE_OPENAI_HEAVY_TIMEOUT_SECONDS', '180'))
# Every week it plans is paid for: how many one person can have in 24 hours.
WELLNESS_AI_WEEKS_PER_DAY = int(os.environ.get('WELLNESS_AI_WEEKS_PER_DAY', '10'))

# Login
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/dashboard/'

# Onboarding
# Users must finish the onboarding questionnaire before reaching the rest of the app
# (see onboarding/access.py). Set ONBOARDING_GATE_ENABLED=false to roll the migrations out
# first and switch the gate on afterwards; it is on unless explicitly disabled.
ONBOARDING_GATE_ENABLED = os.environ.get('ONBOARDING_GATE_ENABLED', 'True').lower() != 'false'
# Seconds to wait for the language model when interpreting an onboarding answer.
ONBOARDING_LLM_TIMEOUT_SECONDS = float(os.environ.get('ONBOARDING_LLM_TIMEOUT_SECONDS', '20'))

# Mentor chat context and memory (see docs/chat-context.md).
# Switch remembering (extraction and use of memories) or conversation summaries off without
# a deploy. Everything else about the context is bounded by the limits in mentor/limits.py.
MENTOR_MEMORY_ENABLED = os.environ.get('MENTOR_MEMORY_ENABLED', 'True').lower() != 'false'
MENTOR_SUMMARY_ENABLED = os.environ.get('MENTOR_SUMMARY_ENABLED', 'True').lower() != 'false'
# Optional overrides for those limits, for example {'history_tokens': 2000}.
MENTOR_CONTEXT = {}
