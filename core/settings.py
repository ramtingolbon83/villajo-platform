
import os
import warnings
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.templatetags.static import static
from django.urls import reverse_lazy
from dotenv import load_dotenv
from unfold_farsi.settings import apply_unfold_farsi_defaults

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


# ==================================================
#                  Env helpers
# ==================================================
def env_bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }



def env_list(name):
    return [
        item.strip() for item in os.environ.get(name, "").split(",") if item.strip()
    ]


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None





def env_list(name):
    return [
        item.strip() for item in os.environ.get(name, "").split(",") if item.strip()
    ]


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer.") from None



# ==================================================
#                  Core security
# ==================================================
SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
# Key rotation: put the previous key(s) here so old sessions/signatures stay valid for a while
SECRET_KEY_FALLBACKS = env_list("DJANGO_SECRET_KEY_FALLBACKS")

DEBUG = env_bool("DJANGO_DEBUG", False)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS")
USE_X_FORWARDED_HOST = False

# Behind a TLS-terminating proxy (nginx, load balancer) set DJANGO_BEHIND_PROXY=True
# and NUM_PROXIES to the number of proxies in front of Django.
BEHIND_PROXY = env_bool("DJANGO_BEHIND_PROXY", False)
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
NUM_PROXIES = env_int("NUM_PROXIES", 1 if BEHIND_PROXY else 0)

ADMIN_URL = os.environ.get("DJANGO_ADMIN_URL", "admin/").lstrip("/")
if ADMIN_URL and not ADMIN_URL.endswith("/"):
    ADMIN_URL += "/"

JWT_SIGNING_KEY = os.environ.get("JWT_SIGNING_KEY") or (SECRET_KEY if DEBUG else None)

if not DEBUG:
    if len(SECRET_KEY) < 50 or SECRET_KEY.startswith("django-insecure"):
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY is too weak (min 50 random chars)."
        )
    if not ALLOWED_HOSTS or "*" in ALLOWED_HOSTS:
        raise ImproperlyConfigured(
            "Set DJANGO_ALLOWED_HOSTS to explicit hostnames (no '*')."
        )
    if not JWT_SIGNING_KEY or JWT_SIGNING_KEY == SECRET_KEY:
        raise ImproperlyConfigured(
            "JWT_SIGNING_KEY is required and must differ from SECRET_KEY."
        )
    if ADMIN_URL == "admin/":
        warnings.warn(
            "DJANGO_ADMIN_URL is the default 'admin/'; use a non-guessable path.",
            stacklevel=1,
        )

AUTH_USER_MODEL = "accounts.Account"

# ---------- HTTPS / headers / cookies ----------
SECURE_SSL_REDIRECT = not DEBUG
SECURE_HSTS_SECONDS = 0 if DEBUG else env_int("DJANGO_HSTS_SECONDS", 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = env_bool("DJANGO_HSTS_PRELOAD", False)  # opt in only when sure
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

SESSION_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 8  # admin sessions: 8 hours
CSRF_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")
if (
    not DEBUG
):  # __Host- prefix: browser refuses the cookie unless Secure + Path=/ + no Domain
    SESSION_COOKIE_NAME = "__Host-sessionid"
    CSRF_COOKIE_NAME = "__Host-csrftoken"

# ---------- Request / upload limits ----------
DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024  # non-file request body
DATA_UPLOAD_MAX_NUMBER_FIELDS = 500
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024  # larger files spool to disk
FILE_UPLOAD_PERMISSIONS = 0o640
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o750
# NOTE: total body size must also be capped at the web server (nginx client_max_body_size 6m)

# ---------- Passwords / auth ----------
PASSWORD_HASHERS = [
    *(
        ["django.contrib.auth.hashers.Argon2PasswordHasher"]
        if find_spec("argon2")
        else []
    ),
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
PASSWORD_RESET_TIMEOUT = 60 * 60  # 1 hour

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]


# ==================================================
#              Applications & middleware
# ==================================================
HAS_CORS = find_spec("corsheaders") is not None
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS")
if CORS_ALLOWED_ORIGINS and not HAS_CORS:
    raise ImproperlyConfigured(
        "CORS origins are set but 'django-cors-headers' is not installed."
    )
if DEBUG and HAS_CORS and not CORS_ALLOWED_ORIGINS:  # local frontend dev servers
    CORS_ALLOWED_ORIGINS = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
    ]

INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "unfold_farsi",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    *(["corsheaders"] if HAS_CORS else []),
    "django_filters",
    "jalali_date",
    "rest_framework_simplejwt.token_blacklist",
    "rest_framework",
    "drf_spectacular",
    "accounts",
    "bookings",
    "properties",
    "payments",
    "reviews",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    *(["corsheaders.middleware.CorsMiddleware"] if HAS_CORS else []),
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# CORS: only the API, only listed origins, no cookies (JWT travels in the Authorization header)
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_CREDENTIALS = False
CORS_URLS_REGEX = r"^/api/.*$"

ROOT_URLCONF = "core.urls"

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

WSGI_APPLICATION = "core.wsgi.application"


# ==================================================
#                    Database
# ==================================================
_db_options = {
    "charset": "utf8mb4",
    "init_command": "SET sql_mode='STRICT_ALL_TABLES'",  # never silently truncate/alter data
}
if os.environ.get("DB_SSL_CA"):
    _db_options["ssl"] = {"ca": os.environ["DB_SSL_CA"]}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ["DB_NAME"],
        "USER": os.environ["DB_USER"],
        "PASSWORD": os.environ["DB_PASSWORD"],
        "HOST": os.environ["DB_HOST"],
        "PORT": os.environ["DB_PORT"],
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": _db_options,
    }
}


# ==================================================
#                      Cache
# ==================================================
# Throttle counters live here: with several workers they MUST be in a shared cache.
if os.environ.get("REDIS_URL"):
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": os.environ["REDIS_URL"],
        }
    }
else:
    if not DEBUG:
        warnings.warn(
            "REDIS_URL is not set: rate limiting is per-process and can be bypassed.",
            stacklevel=1,
        )
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}


# ==================================================
#            Internationalization / files
# ==================================================
LANGUAGE_CODE = "fa-ir"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"


# ==================================================
#                      Email
# ==================================================
if DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
    EMAIL_PORT = env_int("EMAIL_PORT", 587)
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = True
    EMAIL_TIMEOUT = 10
    DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER)


UNFOLD = apply_unfold_farsi_defaults(
    {
        "SITE_TITLE": "پنل مدیریت",
        "SITE_HEADER": "پنل مدیریت",
        "SHOW_HISTORY": True,
        "SHOW_LANGUAGES": False,
        "SIDEBAR": {
            "show_search": True,
            "show_all_applications": True,
            "navigation": [
                {
                    "title": "مدیریت اقامتگاه ها",
                    "separator": False,
                    "collapsible": False,
                    "items": [
                        {
                            "title": "املاک",
                            "icon": "home",
                            "link": reverse_lazy(
                                "admin:properties_property_changelist"
                            ),
                        },
                        {
                            "title": "کشورها",
                            "icon": "public",
                            "link": reverse_lazy("admin:properties_country_changelist"),
                        },
                        {
                            "title": "استان‌ها / ایالت‌ها",
                            "icon": "map",
                            "link": reverse_lazy(
                                "admin:properties_province_changelist"
                            ),
                        },
                        {
                            "title": "شهرستان‌ها / ناحیه‌ها",
                            "icon": "location_city",
                            "link": reverse_lazy("admin:properties_county_changelist"),
                        },
                        {
                            "title": "بخش‌ها",
                            "icon": "signpost",
                            "link": reverse_lazy(
                                "admin:properties_district_changelist"
                            ),
                        },
                        {
                            "title": "دهستان‌ها / روستاها",
                            "icon": "holiday_village",
                            "link": reverse_lazy(
                                "admin:properties_ruraldistrict_changelist"
                            ),
                        },
                        {
                            "title": "شهرها",
                            "icon": "apartment",
                            "link": reverse_lazy("admin:properties_city_changelist"),
                        },
                        {
                            "title": "امکانات رفاهی",
                            "icon": "pool",
                            "link": reverse_lazy("admin:properties_amenity_changelist"),
                        },
                        {
                            "title": "دسته‌بندی‌ها",
                            "icon": "category",
                            "link": reverse_lazy(
                                "admin:properties_category_changelist"
                            ),
                        },
                        {
                            "title": "قوانین لغو رزرو",
                            "icon": "event_busy",
                            "link": reverse_lazy(
                                "admin:properties_cancellationpolicy_changelist"
                            ),
                        },
                        {
                            "title": "وضعیت های تایید ملک",
                            "icon": "verified",
                            "link": reverse_lazy(
                                "admin:properties_propertyverification_changelist"
                            ),
                        },
                    ],
                }
            ],
        },
        "COLORS": {
            "base": {
                "50": "oklch(97.8% .006 60)",
                "100": "oklch(94.5% .012 55)",
                "200": "oklch(88.5% .018 50)",
                "300": "oklch(78% .025 45)",
                "400": "oklch(64% .03 40)",
                "500": "oklch(50% .035 38)",
                "600": "oklch(40% .035 36)",
                "700": "oklch(32% .03 34)",
                "800": "oklch(24% .025 32)",
                "900": "oklch(17% .02 30)",
                "950": "oklch(11% .015 28)",
            },
            "primary": {
                "50": "oklch(96% .025 195)",
                "100": "oklch(91% .045 193)",
                "200": "oklch(83% .07 191)",
                "300": "oklch(73% .09 189)",
                "400": "oklch(62% .1 187)",
                "500": "oklch(52% .095 185)",
                "600": "oklch(44% .085 184)",
                "700": "oklch(37% .07 183)",
                "800": "oklch(30% .055 182)",
                "900": "oklch(24% .04 181)",
                "950": "oklch(16% .03 180)",
            },
            "font": {
                "subtle-light": "var(--color-base-500)",
                "subtle-dark": "var(--color-base-400)",
                "default-light": "var(--color-base-700)",
                "default-dark": "var(--color-base-200)",
                "important-light": "var(--color-base-900)",
                "important-dark": "var(--color-base-50)",
            },
        },
    },
    static=static,
)
JALALI_DATE_DEFAULTS = {
    "LIST_DISPLAY_AUTO_CONVERT": True,
    "Strftime": {
        "date": "%y/%m/%d",
        "datetime": "%H:%M:%S _ %y/%m/%d",
    },
}


# ==================================================
#                  Django REST framework
# ==================================================
_renderers = ["rest_framework.renderers.JSONRenderer"]
if DEBUG:
    _renderers.append("rest_framework.renderers.BrowsableAPIRenderer")

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": tuple(_renderers),
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    # Closed by default; every public endpoint must opt in explicitly (AllowAny)
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 50,
    "URL_FORMAT_OVERRIDE": None,  # no ?format= switching
    "DEFAULT_THROTTLE_CLASSES": (
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",  # active only on views with throttle_scope
    ),
    "DEFAULT_THROTTLE_RATES": {
        "anon": "1000/hour",
        "user": "3000/hour",
        "login": "10/min",
        "token_refresh": "30/min",
        "register": "10/hour",
        "password_reset": "5/hour",
        "upload": "60/hour",

    },
    "NUM_PROXIES": NUM_PROXIES,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Villajo API",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": (
        ["rest_framework.permissions.AllowAny"]
        if DEBUG
        else ["rest_framework.permissions.IsAdminUser"]
    ),
    # نام‌گذاری صریح enumهای «status» تا برخورد نام در schema پیش نیاید
    "ENUM_NAME_OVERRIDES": {
        "PropertyStatusEnum": "properties.models.PropertyStatus",
        "VerificationStatusEnum": "properties.models.VerificationStatus",
        "PropertyOwnerActionEnum": ["published", "paused", "archived"],

    },
    "NUM_PROXIES": NUM_PROXIES,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Villajo API",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=10),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
    "ALGORITHM": "HS256",
    "SIGNING_KEY": JWT_SIGNING_KEY,  # separate from Django's SECRET_KEY
    "ISSUER": "villajo-platform",
}


# ==================================================
#                      Logging
# ==================================================
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "standard"},
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
    "loggers": {
        # failed logins, suspicious operations, bad hosts, CSRF failures ...
        "django.security": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
    },
}
