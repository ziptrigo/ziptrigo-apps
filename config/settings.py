"""
Django settings for the ZipTrigo site.

One project hosts every app: the shared ones (`core`, `accounts`, `billing`) and the products
(`qr_code`, `file_transfer`, ...). See `CLAUDE.md` for how the apps are allowed to depend on each
other.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/6.0/ref/settings/
"""

import os
import sys
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from .environment import select_env
from .secret_checks import insecure_secrets
from .static_headers import add_static_headers

# Build paths inside the project like this: PROJECT_ROOT / 'subdir'.
# PROJECT_ROOT, aka BASE_DIR.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

# Load environment variables from the selected `.env.<ENVIRONMENT>` file.
# This must happen before reading any `os.getenv(...)` values.

# Test runs may have multiple env files in the repo; default to local. (`ty`, which replaced mypy for
# static analysis, is a standalone binary that never imports this module, so there's no equivalent
# sentinel to check for it.)
_RUNNING_TOOLING = 'pytest' in sys.modules
if _RUNNING_TOOLING:
    os.environ.setdefault('ENVIRONMENT', 'local')

_selection = select_env(PROJECT_ROOT)

# Fail fast if env selection is broken; otherwise we'd silently read wrong defaults. Tests and
# static analysis must not require machine-local configuration, so they fall back to the defaults
# baked into this module.
if _selection.errors and not _RUNNING_TOOLING:
    raise RuntimeError('\n'.join(_selection.errors))

if _selection.environment:
    os.environ.setdefault('ENVIRONMENT', _selection.environment.value)
if _selection.env_path:
    load_dotenv(dotenv_path=_selection.env_path)

# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.getenv(
    'SECRET_KEY', 'django-insecure-8eho-(3@jki^spuj0q%+k!m9a@%d82mqy+fxe65w)6jr_e=ld2'
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.getenv('DEBUG', 'False').lower() in ['true', '1']

ALLOWED_HOSTS: list[str] = [
    h.strip() for h in os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',') if h.strip()
]


# Application definition
# Order matters for template and static lookups: `core` comes first so its `admin/` overrides win.
INSTALLED_APPS = [
    'apps.core',
    'jazzmin',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Shared services
    'apps.accounts',
    'apps.billing',
    'apps.feedback',
    # Not a product: the website (home page, FAQ, one page per app, sitemap, robots.txt, 404).
    'apps.web',
    # Not a product: the vendors Receipts (and later W-9 Tracker) share.
    'apps.vendors',
    # Products
    'apps.qr_code',
    'apps.file_transfer',
    'apps.receipts',
    'apps.short_url',
    'apps.todo',
    'apps.notes',
    'apps.world_time',
    'apps.w9',
    # Task queue: an ORM-backed store for `django.tasks` (Django 6's built-in task queue API).
    'django_tasks_db',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # `X-Robots-Tag: noindex` on every answer under `NOINDEX_PATH_PREFIXES`, errors and redirects
    # included, so it sits outside CommonMiddleware and CSRF (issue #430).
    'apps.core.middleware.NoindexPathsMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    # Before the acting middleware, which adds a message when it ends or refuses a switch.
    'django.contrib.messages.middleware.MessageMiddleware',
    # While a user acts as another account (issue #422) `request.user` is that account for the
    # rest of the stack (and the views); `request.real_user` is who is signed in. Needs
    # `request.user` and messages.
    'apps.accounts.middleware.ActingMiddleware',
    # Activates the signed-in user's time zone for the request (issue #177); needs `request.user`.
    'apps.accounts.middleware.TimezoneMiddleware',
    # An htmx request that lost its session navigates to the login page instead of swapping it in.
    'apps.core.middleware.HtmxLoginRedirectMiddleware',
    # Sends a signed-in user who has not accepted the current terms to the accept page (#96).
    'apps.accounts.middleware.TermsAcceptanceMiddleware',
    # Which entry point a request is, for the To-do activity log (issue #274).
    'apps.core.request_channel.RequestChannelMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]
# Paths `TimezoneMiddleware` leaves alone: it would otherwise resolve `request.user` (a session and
# a user query) on the hot public ones. The short links, the download page and the shared note
# pages (`/n/<code>`, issue #260), shared QR codes (`/q/<code>`, issue #5) and the W-9s sent to
# accounting (`/w9s/<code>`) and the requests for a vendor's W-9 (`/w9r/<code>`, issue #360) serve visitors, not accounts, static files render nothing, and
# the API authenticates with JWTs, not sessions, so none of them has a saved zone to activate;
# they render in `TIME_ZONE` (UTC).
# The service worker, the manifest and the push answer endpoint (issue #239) are fetched by the
# browser on its own, with nothing to render in a zone.
TIMEZONE_MIDDLEWARE_SKIP_PREFIXES = (
    '/go/',
    '/s/',
    '/t/',
    '/n/',
    '/w/',
    '/q/',
    '/w9s/',
    '/w9r/',
    '/static/',
    '/api/',
    '/sw.js',
    '/manifest.webmanifest',
    '/push/action/',
)

# Public capability-link pages: every answer under these prefixes (404s, CSRF refusals,
# redirects and 500s too) says `X-Robots-Tag: noindex, nofollow`, because the website's
# robots.txt leaves them crawlable so crawlers see it (issue #430). `NoindexPathsMiddleware`.
NOINDEX_PATH_PREFIXES = ('/t/',)

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.core.context_processors.products',
                'apps.core.context_processors.acting',
                'apps.accounts.context_processors.delegation',
                'apps.billing.context_processors.credits',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

# `DATABASE_URL` (e.g. `postgres://user:pass@host:5432/name`) when set; SQLite in the project root
# otherwise, for local development and tests. Production must set it (checked below): inside the
# container, `db.sqlite3` would be lost on every redeploy.
DATABASE_URL = os.getenv('DATABASE_URL', '')

if DATABASE_URL:
    DATABASES = {
        'default': dj_database_url.parse(DATABASE_URL, conn_max_age=600, conn_health_checks=True)
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': PROJECT_ROOT / 'db.sqlite3',
        }
    }

if os.getenv('ENVIRONMENT') == 'prod' and not DATABASE_URL:
    raise ImproperlyConfigured(
        'Set DATABASE_URL in production; the SQLite fallback would be lost on every redeploy.'
    )


# Cache: general-purpose caching on `'default'`, plus (only when `CACHE_URL` is set) a dedicated
# `'ratelimit'` alias `apps.core.ratelimit` can use instead of its DB-backed default -- see
# `RATELIMIT_STORAGE` below.
# - Tests (`_RUNNING_TOOLING`): `LocMemCache` on both aliases -- no shared service to depend on,
#   and each test process gets its own isolated dict. Rate limiting defaults to disabled under
#   pytest anyway (see `RATELIMIT_ENABLE` below); tests that enable it either exercise the DB
#   storage path directly (`RATELIMIT_STORAGE` also defaults to `'db'` under pytest, same as
#   local/prod without `CACHE_URL` -- "runs on the test DB naturally") or opt into this `'ratelimit'`
#   LocMem alias with `override_settings(RATELIMIT_STORAGE='cache')` to exercise that path's logic
#   instead (see `apps/core/tests/test_ratelimit.py`).
# - `CACHE_URL` set (any environment): `RedisCache` on both aliases, and `RATELIMIT_STORAGE`
#   becomes `'cache'` -- for when there's a shared Redis worth pointing rate limiting (or the
#   site's general cache) at. A full cache URL, e.g. `redis://host:6379/0`; requires the `redis`
#   package to actually be installed at runtime (not a hard dependency of this project, since it's
#   opt-in).
# - Otherwise (local/prod default): just `'default'` (`LocMemCache`, per-process -- fine for the
#   site's own incidental caching needs). No `'ratelimit'` alias at all: `RATELIMIT_STORAGE` is
#   `'db'`, which doesn't use a cache backend (see `apps.core.ratelimit.limiter`'s docstring for
#   why not `DatabaseCache`, which this replaced -- issue #53 code review).
CACHE_URL = os.getenv('CACHE_URL', '')

if _RUNNING_TOOLING:
    CACHES = {
        'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
        'ratelimit': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
    }
elif CACHE_URL:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': CACHE_URL,
        },
        'ratelimit': {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': CACHE_URL,
        },
    }
else:
    CACHES = {
        'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
    }


# Rate limiting (issue #53): `apps.core.ratelimit` enforces every entry in `RATELIMIT_RULES`.
# `RATELIMIT_ENABLE` is the project-wide kill switch -- off by default under pytest so unrelated
# tests can't become flaky by incidentally tripping a limit; tests that specifically exercise a
# limit turn it on with the `settings`/`override_settings` fixture.
RATELIMIT_ENABLE = os.getenv(
    'RATELIMIT_ENABLE', 'False' if _RUNNING_TOOLING else 'True'
).lower() in ('true', '1')

# Which storage backend `apps.core.ratelimit` counts hits against (issue #53 code review):
# `'cache'` (the `'ratelimit'` alias above -- `RedisCache` in practice, since that's the only case
# that sets `CACHE_URL`) when one's configured, `'db'` otherwise (`apps.core.models.RateLimitCounter`,
# an atomic upsert against whichever database `DATABASES['default']` already is -- Postgres in
# prod, SQLite under pytest). `'db'` is also what local/prod get with no `CACHE_URL`, and what pytest
# gets by default with no `CACHE_URL` set for test runs either -- see `apps/core/ratelimit/limiter.py`'s
# docstring for both backends' semantics and why `DatabaseCache` (this setting's predecessor) was
# replaced rather than fixed in place.
RATELIMIT_STORAGE = 'cache' if CACHE_URL else 'db'

# Trusted proxies for `apps.core.services.client_ip.client_ip` (issue #53 code review): a
# comma-separated list of IPs and/or CIDRs. `X-Real-IP` is only honoured when `REMOTE_ADDR` (the
# actual TCP peer, which a client can't spoof) matches one of these -- otherwise `REMOTE_ADDR`
# itself is used, so a client that can reach this app directly can never forge its own IP for
# rate limiting or `DownloadEvent.ip`/`Transfer.sender_ip` just by setting the header. The default
# covers loopback + RFC 1918 + unique-local IPv6 (`fc00::/7`): this project's own nginx reaches
# gunicorn over a private Docker bridge address, never a public one -- **gunicorn itself must only
# ever be published on an internal interface in production** (never bound to a public one
# directly), since anything that can open a TCP connection straight to gunicorn can set
# `X-Real-IP` to whatever it likes and this setting is the only thing standing between that and a
# forged client IP.
_DEFAULT_TRUSTED_PROXIES = '127.0.0.0/8,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,fc00::/7'
TRUSTED_PROXIES = [
    entry.strip()
    for entry in os.getenv('TRUSTED_PROXIES', _DEFAULT_TRUSTED_PROXIES).split(',')
    if entry.strip()
]

# name -> (max hits, window in seconds). Every limit is deliberately generous headroom against
# abuse (scripted brute force, storage/SES cost, CPU-bound rendering), not a precise per-user
# quota -- see `apps/core/ratelimit/limiter.py` for the counting scheme this reads into.
#
# Keyed per client IP (`apps.core.services.client_ip`) unless noted; "per account"/"per email"
# rules run *in addition to* the matching per-IP rule, not instead of it, so a single victim
# account/address can't be hammered from many IPs, and a single IP can't be used to hammer many
# accounts/addresses, without either rule alone having to be uncomfortably strict.
RATELIMIT_RULES: dict[str, tuple[int, int]] = {
    # -- accounts: login, signup, password reset, email confirmation --
    # Login (issue #53 code review: no rule here is a lockout -- see
    # `apps.accounts.services.login_throttle`'s module docstring for the full reasoning):
    # - `LOGIN_IP`: per-IP, throttles scripted credential stuffing regardless of which account(s)
    #   it targets.
    # - `LOGIN_ACCOUNT_IP`: strict, per submitted-email-*and*-IP, counts every attempt regardless
    #   of outcome. Throttles one attacking IP hammering one target account hard, without needing
    #   to know whether the password was right, and -- because it's scoped to *that* IP -- never
    #   affects the real owner's own login from their own IP.
    # - `LOGIN_ACCOUNT`: looser, per submitted email alone, but counts only *failed* attempts
    #   (checked with `peek` before `authenticate()`, only recorded once `authenticate()` actually
    #   returns `None`). A backstop against the same account being brute-forced from many
    #   different IPs (each with its own `LOGIN_ACCOUNT_IP` budget) -- and, because only failures
    #   count, submitting a victim's email with *wrong* passwords can never by itself lock the
    #   real owner out of their own, correct one.
    # Shared between the session view (`POST /account/login/`) and the JWT endpoint
    # (`POST /api/auth/login`) -- same keys, same budgets, so one surface can't double the other's
    # allowance.
    'LOGIN_IP': (20, 5 * 60),
    'LOGIN_ACCOUNT_IP': (10, 5 * 60),
    'LOGIN_ACCOUNT': (30, 15 * 60),
    # Signup sends a confirmation email (SES cost); no per-account rule makes sense pre-signup.
    'SIGNUP_IP': (5, 60 * 60),
    # Captcha attempts on the register page (issue #117): every submission that reaches the
    # Turnstile check costs one outbound call to Cloudflare, which this bounds. Looser than
    # `SIGNUP_IP` (which only counts submissions that passed the captcha), so a person who fails
    # the check a few times still gets through.
    'SIGNUP_CAPTCHA_IP': (30, 60 * 60),
    # Signing up with an address that already has an account emails its owner (issue #125) -- a
    # "you already have an account" notice, or, for an account never confirmed, a "finish setting
    # up" link -- and the page itself answers the same as for a new address, so it can't be used to
    # find out whether an address is registered. Per (lower-cased) address across every IP: the
    # form is open to anyone with a solved captcha, so without these it would be a way to flood a
    # stranger's inbox. One an hour is plenty for the owner who forgot they had signed up, and the
    # daily ceiling stops a patient sender from getting one in every hour all day (`SIGNUP_IP`
    # bounds how fast a single IP can try). Both are checked together and counted only when an email
    # is actually queued; over either, the email is skipped silently and the response doesn't
    # change. (Locking down an unconfirmed account is not rate limited: it is what protects it.)
    'SIGNUP_EXISTING_EMAIL': (1, 60 * 60),
    'SIGNUP_EXISTING_EMAIL_DAY': (3, 24 * 60 * 60),
    # Forgot-password: the response is identical whether or not the account exists either way, so
    # a 429 here reveals nothing a normal response wouldn't already hide (CLAUDE.md: must not leak
    # existence) -- but there's no "authenticate()" here to gate a failed-only counter on (every
    # submission has the same, single outcome), so the per-email protection is a flat cap instead,
    # same idea as login's split: `FORGOT_PASSWORD_EMAIL_IP` is the strict per-(email, IP) budget,
    # `FORGOT_PASSWORD_EMAIL` a looser one across every IP -- a third party who merely knows a
    # victim's address needs many different IPs to exhaust the looser cap and actually block their
    # reset, rather than the handful of same-IP requests the old single per-email rule allowed.
    'FORGOT_PASSWORD_IP': (10, 60 * 60),
    'FORGOT_PASSWORD_EMAIL_IP': (3, 60 * 60),
    'FORGOT_PASSWORD_EMAIL': (15, 60 * 60),
    # Sign-in by emailed code or link (issue #295). Requesting one answers the same whether or not
    # the address has an account (queued for every submission, like forgot-password), so these are
    # flat caps that reveal nothing: `_IP` bounds one client, `_EMAIL_IP` is the strict per-(address,
    # IP) budget and `_EMAIL` a looser one across every IP (a third party who knows an address
    # needs many IPs to use up the looser one). Each *new* code also supersedes the previous one, so
    # these also bound how often someone can invalidate a victim's pending code. Checking a code
    # mirrors password login: `LOGIN_OTP_VERIFY_IP` per IP (also the only rule on the emailed
    # link's POST, a 43-character token nobody can guess), `LOGIN_OTP_VERIFY_EMAIL_IP` strict per
    # (address, IP) on every attempt and `LOGIN_OTP_VERIFY_EMAIL` looser per address across IPs,
    # counting only *failed* codes. On top of those, a code is burned after
    # `CoreSettings.email_verification_max_attempts` wrong guesses. `LOGIN_OTP_VERIFY_EMAIL_DAY`
    # is the daily ceiling on failures per address across every IP and window. Without it the
    # 15-minute rule allows 30 x 96 = 2,880 failures a day, and the row limit (5 tries a code) with
    # `LOGIN_OTP_REQUEST_EMAIL` (10 codes an hour) allows 10 x 24 x 5 = 1,200 guesses a day against
    # one address: ~0.12% of a 6-digit code space a day, forever. 50 a day caps a distributed
    # guesser at 50 / 10^6 = 0.005% a day, while an owner's honest typos (a handful) never get near
    # it. Failures only, peeked before checking. A stranger can also use these per-address budgets
    # up to give the owner a 429; that costs only this way
    # in (see `apps.accounts.services.login_otp`).
    'LOGIN_OTP_REQUEST_IP': (10, 60 * 60),
    'LOGIN_OTP_REQUEST_EMAIL_IP': (5, 60 * 60),
    'LOGIN_OTP_REQUEST_EMAIL': (10, 60 * 60),
    'LOGIN_OTP_VERIFY_IP': (20, 5 * 60),
    'LOGIN_OTP_VERIFY_EMAIL_IP': (10, 5 * 60),
    'LOGIN_OTP_VERIFY_EMAIL': (30, 15 * 60),
    'LOGIN_OTP_VERIFY_EMAIL_DAY': (50, 24 * 60 * 60),
    # Resend-confirmation: per-IP here; the per-*email*-per-day cap is enforced once, centrally,
    # by `EMAIL_VERIFICATION_START_EMAIL` below (every caller of
    # `apps.core.services.email_verification.start` shares it, including this endpoint).
    'RESEND_CONFIRMATION_IP': (10, 60 * 60),
    # The "Confirm my email" button the emailed link lands on (`POST /account/confirm-email/<token>/`).
    # Only the POST costs anything (a token lookup and one conditional write); the GET that shows
    # the button is cheap and unmetered. Generous: a real person clicks once, perhaps twice, and an
    # office/CGNAT address may see a whole team confirm at once.
    'CONFIRM_EMAIL_IP': (30, 10 * 60),
    # "Sign in with Google" callback (issue #91): every real sign-in is one hit, so this is
    # headroom for a shared NAT/office IP signing in at the same time, not a per-user quota. The
    # callback does an outbound token exchange with Google per call, which is what this protects.
    'GOOGLE_LOGIN_IP': (30, 5 * 60),
    # `POST /api/auth/google` (issue #251): a Google ID token for our JWTs. Charged before the token
    # is verified, every call. A real app signs in once in a long while (refresh tokens last
    # weeks), so this is headroom for a shared NAT/office IP, not a per-user quota; verification is
    # local (Google's keys are cached), the limit bounds forged-token and account-probing noise.
    'GOOGLE_TOKEN_IP': (30, 5 * 60),
    # "Sign in with Microsoft" callback (issue #156): the same reasoning and numbers as
    # `GOOGLE_LOGIN_IP` (an outbound token exchange per call, headroom for a shared NAT/office IP).
    'MICROSOFT_LOGIN_IP': (30, 5 * 60),
    # Change password on the account page: logged in, so keyed per user, and counts *every*
    # attempt before the current password is checked -- a stolen session can't brute-force the
    # password through it, even with parallel requests (a failed-only counter, checked with `peek`
    # first, lets a whole burst through before the first failure is recorded). Only the session's
    # own user can spend it, so there's no lockout of anyone else to avoid; the budget leaves room
    # for a few typos in the new password.
    'CHANGE_PASSWORD_USER': (10, 15 * 60),
    # Changing the email with `PUT /api/account`: it answers 400 "Email already in use" for an
    # address that has an account (issue #125), so every attempted *change* counts, keyed per user
    # and charged before that check -- the caller is logged in, so this bounds how many addresses
    # one account can probe, and a real change is a once-in-a-blue-moon event (a few typos at most).
    # A name-only update, or resubmitting the current address, is not a change and costs nothing.
    'ACCOUNT_EMAIL_CHANGE_USER': (5, 60 * 60),
    # -- billing: promo codes (issue #70) --
    # Redeeming a code on the account/credits pages, per user and per IP, charged before the code
    # is looked up, so neither a stolen session nor a script can guess codes through the form; a
    # person has one or two codes to type. The register page's code check (before any account
    # exists, so no user to key on) shares the per-IP budget.
    'PROMO_REDEEM_USER': (10, 60 * 60),
    'PROMO_REDEEM_IP': (30, 60 * 60),
    # The credit usage report (issue #347), per user: `GET /api/billing/usage`, the Usage tab's
    # htmx refreshes and the full page's Usage tab share it (the History tab spends none). Every
    # call runs a grouped query over the user's ledger, and a person changing filters makes a
    # handful a minute; charged after the request is validated, so a refused one spends nothing.
    'BILLING_USAGE_USER': (60, 60),
    # The browser's automatic time zone detection (`POST /account/timezone/`, issue #177), per
    # user and charged for every call. A real client posts once per browser session and only
    # while the account has no zone, so it needs a handful at most; the rest is headroom for
    # several devices and tabs, and a bound on a script hammering the endpoint.
    'ACCOUNT_TIMEZONE_USER': (10, 60 * 60),
    # `POST /api/auth/refresh` (issue #252), per user and charged only for a request whose token
    # passed the signature, user, status and `pwd` checks (garbage never touches a budget). A client
    # refreshes when its access token (14 days) runs out, so a handful a day at most; 60/hour is
    # headroom for several devices and widgets racing, and a bound on a stolen token being farmed
    # for siblings inside the grace window.
    'REFRESH_USER': (60, 60 * 60),
    # -- core: Web Push (issue #239) --
    # Saving this browser's push subscription (`POST /push/subscribe/`), per user and charged for
    # every call. A browser posts once when push is turned on and once per sign-in after that, so a
    # person needs a handful; the rest is headroom for several devices and a bound on a script.
    'PUSH_SUBSCRIBE_USER': (30, 60 * 60),
    # -- core: shared email verification (`apps.core.services.email_verification.start`) --
    # The per-email-address-per-day cap on verification *starts* (CLAUDE.md Known gaps: a resend
    # every 60s cooldown alone still allows ~1,440 sends/day, each with fresh guess attempts).
    # Applies within each caller-supplied `rate_limit_group` (`start`'s parameter -- default the
    # `purpose`), across every purpose *within* that group -- so `accounts`' account-lifecycle
    # emails and `file_transfer`'s anonymous-send emails (a single shared group across every
    # transfer's own per-transfer purpose) draw from separate budgets and can't starve each other,
    # while still closing the cross-transfer version of the gap within file_transfer's own group
    # (issue #53 code review; see `start`'s docstring).
    'EMAIL_VERIFICATION_START_EMAIL': (20, 24 * 60 * 60),
    # -- qr_code: preview (CPU-bound rendering) and create (writes to media) --
    # Both require login on every surface (web + `/api/qr/`), so keyed per user rather than IP.
    'QR_PREVIEW_USER': (30, 60),
    'QR_CREATE_USER': (20, 60),
    # `/go/<code>` short-link redirects: public, high-traffic by design (that's the point of a QR
    # code), so deliberately generous. See `apps/qr_code/views/redirect.py` for what happens when
    # this is exceeded: redirect anyway (a real visitor behind a busy shared IP/NAT must never see
    # an error just because someone else scanned the same code), but skip the scan-count write --
    # this rule exists to protect `QRCode.scan_count`'s *accuracy* under that kind of shared-IP
    # burst, not to shed load (an increment is already one cheap `UPDATE`; the redirect itself is
    # the expensive-if-anything part, and that never gets skipped).
    'QR_REDIRECT_IP': (120, 60),
    # Sharing a QR code (issue #5). The shared page `/q/<code>`, public: per IP, charged *before*
    # the code is looked up so made-up codes spend it too; over it a plain 429 page. One person
    # opening a shared code is one hit, so a crowd behind one NAT address (a classroom, an office)
    # must not see an error: 120/min is sized for that, while a script scraping it is shed.
    'QR_SHARE_VIEW_IP': (120, 60),
    # The shared image `/q/<code>/image` (and its download), on its own looser rule: a page view
    # loads the image and a download is a second request, so charging them to the page's budget
    # would halve it. Per IP, before the lookup, a plain 429 page over it.
    'QR_SHARE_IMAGE_IP': (300, 60),
    # The owner's share panel: creating and editing a link. Per user, validated first and charged
    # after (a refused form spends nothing). Revoking is never rate limited: an owner who learns
    # that a link leaked must be able to kill it at once (World Time's event delete is the same).
    'QR_SHARE_USER': (60, 60),
    # Inviting someone to use some of your apps (issue #422), and resending the invitation: per
    # user, **one hit per email queued** (`services.delegation.charge_invite_emails`, called only
    # after every other refusal, peeked first, so a refused request spends nothing). 20 an hour
    # bounds how much one account emails strangers; the 10 minute cooldown per invitation and the
    # cap of 20 live grants per account bound the rest.
    'DELEGATION_INVITE_USER': (20, 3600),
    # Starting to act as another account (issue #422): per **real** user, charged each time a switch
    # starts (the account menu, the account page, the switch list). Loose: it is only there so a
    # script can't write a log row per request; a person switching by hand never gets near 60 an hour.
    'DELEGATION_SWITCH_USER': (60, 3600),
    # Emailing a share link, and resending it (issue #5): per user, **one hit per email queued**
    # (a request for 5 addresses is 5 hits; `services.share_emails.charge_share_emails`, called by
    # `send_link` / `resend` only after every other check, so a refused request spends nothing, and
    # one that doesn't fit emails nobody). It bounds how much one account sends, not at whom: the
    # cooldown per person (10 minutes) and the cap of 20 people per link limit that. Web and, in a
    # later PR, `/api/qr/` share this budget.
    'QR_SHARE_EMAIL_USER': (30, 3600),
    # Abuse reports on a shared QR code (`/q/<code>/report`), the same split as Notes'
    # `NOTES_REPORT_*` and Short URLs' `SU_REPORT_*`: `QR_SHARE_REPORT_IP` is strict, per IP, and
    # counts every submission (charged first, before the link is looked up); `QR_SHARE_REPORT_CODE`
    # is a looser per-QR-code ceiling across every IP, *peeked* before a report is tried and hit only
    # once one was created, so a few addresses can't spend a code's whole budget on attempts that
    # never become a report and lock every genuine reporter out behind them.
    'QR_SHARE_REPORT_IP': (5, 3600),
    'QR_SHARE_REPORT_CODE': (20, 3600),
    # -- short_url (issue #162): the `/s/<code>` redirect and the owner's pages --
    # `/s/<code>` redirects: public and high-traffic by design, so as generous as `/go/<code>`.
    # Same behaviour over the limit (`apps/short_url/views/redirect.py`): charged *before* the
    # lookup, so made-up codes spend the budget too; a known link still redirects (a visitor behind
    # a busy shared IP must never see an error because others followed the same link) but its
    # click event is not recorded, and an unknown code is a 404, never a 429. The rule protects the
    # accuracy of the click counts, it doesn't shed load (nginx's looser `/s/` zone, an infra
    # follow-up, does that). One exception, deliberately unlike `/go/`: a link with a click cap
    # (`max_clicks`) is still counted over the limit, because there the counter is what ends the
    # link, not just a statistic; do not "fix" that to match.
    'SU_REDIRECT_IP': (120, 60),
    # Creating a link (web form and, later, `/api/s/`): per user. Each one is a database row
    # (and a background request to the destination page for its title), so hourly, but well above
    # what a person typing links in does.
    'SU_CREATE_USER': (30, 60 * 60),
    # Pricing a create (`POST /api/s/links/quote`) and, before its own check, a create: per user.
    # Neither writes or spends anything, but each runs a few lookups (owner, cap, alias, retired
    # codes, block list), so this bounds a client that polls or retries a refused create. Loose on
    # purpose: a refused create spends this and not `SU_CREATE_USER`, which stays the budget for
    # real links, and a person or CLI never gets near it.
    'SU_QUOTE_USER': (120, 60),
    # Editing a link (destination, title, tags, expiry, click cap): per user.
    'SU_EDIT_USER': (60, 60 * 60),
    # The QR image of a link (CPU-bound rendering): per user, shared by the dashboard and the
    # link page. Looser than creating: a page of rows can show several at once.
    'SU_QR_USER': (60, 60),
    # The password page of a protected link (`/s/<code>/unlock`), the same split as file
    # transfer's `FT_UNLOCK_*` (and for the same reason, see "Rate limiting" in CLAUDE.md):
    # `SU_PASSWORD_IP` is strict and counts every attempt; `SU_PASSWORD_LINK` is a looser ceiling
    # per link, across every IP, that counts only *wrong* passwords (peeked before the attempt,
    # hit after it fails), so someone who merely knows a code can't lock the real recipients out
    # while one password still can't be guessed from many addresses.
    'SU_PASSWORD_IP': (15, 10 * 60),
    'SU_PASSWORD_LINK': (30, 10 * 60),
    # The preview page (`/s/<code>+`): a page someone opens deliberately, so far fewer than
    # redirects; over the limit it is a plain 429 (unlike the redirect, which never errors).
    'SU_PREVIEW_IP': (60, 60),
    # Abuse reports on a link (`/s/<code>/report`), the same split as file transfer's
    # `FT_REPORT_*` and for the same reason. `SU_REPORT_IP`: strict, every submission counts, since
    # a real visitor reports a handful of links, ever. `SU_REPORT_LINK`: a looser per-link
    # ceiling, peeked before a report is tried and hit only once one was created, so many
    # different people genuinely reporting one bad link aren't throttled by the IP rule alone,
    # while the reports (admin noise, auto-hold triggers) one link can collect per hour are still
    # bounded.
    'SU_REPORT_IP': (5, 60 * 60),
    'SU_REPORT_LINK': (20, 60 * 60),
    # -- todo (issue #178): the To-do pages (and, later, `/api/todo/`) --
    # Creating a task or a subtask: per user, shared by the web and the API. Each one is a row and
    # may cost credits, so well above what a person typing tasks in does, but bounded.
    'TODO_CREATE_USER': (60, 60),
    # Every other change (edit, complete, postpone, trash, reorder, labels, settings): per user,
    # shared by the web and the API. Looser than creating: ticking off a list, or dragging, is a
    # burst of small writes.
    'TODO_EDIT_USER': (240, 60),
    # Adding and editing a comment (issue #180): per user, shared by the web and the API. Every
    # one is a row of up to 10,000 characters (an edit also a revision), so tighter than the
    # other edits; deleting and restoring a comment spend `TODO_EDIT_USER`.
    'TODO_COMMENT_USER': (60, 60),
    # Attachments (issue #184), per user, shared by the web and the API. `start` presigns an
    # upload and creates a row, so it is bounded like a real multi-file upload (a dozen files at
    # a time, retried); `complete` is a free S3 HEAD even for an object that never arrived, so it
    # has its own looser rule rather than riding on `start`'s; a download is a presign, no write.
    'TODO_UPLOAD_USER': (120, 60),
    'TODO_UPLOAD_COMPLETE_USER': (240, 60),
    'TODO_DOWNLOAD_USER': (120, 60),
    # The Shrink button of an image attachment (issue #403): it queues one shrink on the `receipts`
    # worker, so an hourly budget. Charged after every refusal that needs no write; Undo has none.
    'TODO_SHRINK_USER': (120, 3600),
    # The thumbnails of image attachments (issue #344): one `<img>` request per image each time the
    # attachments or comments are drawn, so much looser than the downloads. Over it the image just
    # doesn't load (a JSON 429 with Retry-After), never an error message.
    'TODO_THUMBNAIL_USER': (600, 60),
    # Reading a date out of a task title with the AI (issue #183), `POST /todo/parse/`: per user,
    # charged before the model is called. The page asks after a 600 ms pause in typing, so a
    # person stays far below it; it bounds what a script can make the AI bill.
    'TODO_PARSE_USER': (60, 60),
    # ... and its ceiling per day, checked together with the per-minute rule and counted only when
    # the model is really called: the call is free to the user, so without it one account could
    # make 86,400 a day. A person typing tasks never gets near it. Over it the chip just stops.
    'TODO_PARSE_USER_DAY': (500, 24 * 60 * 60),
    # The search endpoints (issue #181: the search page, its list and a saved filter's page): per
    # user, charged *before* the query. A search scans the user's text columns with a regular
    # expression, so it is the one read that costs real work; a person typing a search and
    # adjusting filters stays well below this. Saved-filter changes spend `TODO_EDIT_USER`.
    'TODO_SEARCH_USER': (60, 60),
    # The "Blocked by" box's suggestions (issue #273), `GET /todo/<n>/blockers/suggest/`: one
    # `LIKE '%...%'` over the user's open tasks per pause in typing, session-bound and cheap, so
    # this is loose; it only bounds a script. Over it the box just offers nothing, never an error.
    'TODO_BLOCKER_SUGGEST_USER': (120, 60),
    # The Markdown preview of the description and comment boxes (issue #436), `POST /todo/preview/
    # description/` and `.../comment/`: one render each time the user chooses Preview (the text is
    # not fetched while typing), session-bound and cheap, so this is loose and only bounds a script.
    # Over it the endpoint answers 204 and the pane says the preview is busy.
    'TODO_PREVIEW_USER': (120, 60),
    # Retiring the email address and issuing a new one (issue #186), per user.
    'TODO_REGENERATE_USER': (5, 60 * 60),
    # Exports (issue #326), the twin of Receipts' `RECEIPTS_EXPORT_*`, per user. "Download files"
    # charges credits and builds zip files of everything, so a handful an hour is plenty (a
    # refused or failed request spends none: it is charged only once the form is valid, right
    # before the export is created); opening the dialog reads every file in the range to quote it,
    # so it is bounded too, loosely (the confirm peeks it before reading and spends a hit when it
    # refuses after reading); downloading a part is a redirect to a presigned URL, cheap but a
    # fresh URL per click; the quick XLSX walks every task in the range, so ten a minute is plenty
    # for a human.
    'TODO_EXPORT_FILES_USER': (5, 60 * 60),
    'TODO_EXPORT_DIALOG_USER': (30, 60),
    'TODO_EXPORT_DOWNLOAD_USER': (60, 60),
    'TODO_EXPORT_XLSX_USER': (10, 60),
    # "Download your data" (issue #416), per user. The abuse limit (at most three exports started
    # in a rolling 30 days) is not a rule here: it is a count of the user's `AccountExport` rows
    # (`services.account_export.limits`), which truly rolls and cannot fail open.
    # `ACCOUNT_EXPORT_DIALOG_USER` bounds reading every app's files to quote them
    # (the dialog, a change of options, asking for the code, the confirm); `ACCOUNT_EXPORT_CODE_USER`
    # the emailed codes sent (the shared cooldown and the daily cap per address bound them further);
    # `ACCOUNT_EXPORT_VERIFY_USER` every code typed (the row burns after a few wrong ones anyway);
    # `ACCOUNT_EXPORT_DOWNLOAD_USER` a redirect to a presigned URL, cheap but a fresh URL per click.
    'ACCOUNT_EXPORT_DIALOG_USER': (30, 60),
    'ACCOUNT_EXPORT_CODE_USER': (5, 60 * 60),
    'ACCOUNT_EXPORT_VERIFY_USER': (20, 60 * 60),
    'ACCOUNT_EXPORT_DOWNLOAD_USER': (60, 60),
    # -- notes (issue #260): the Notes pages (and, later, `/api/notes/`) --
    # Creating a note (and duplicating or restoring one that may cost credits): per user, shared
    # by the web and the API. Each is a row of up to 50,000 characters and may cost credits.
    'NOTES_CREATE_USER': (60, 60),
    # Every other change (save, ticking a box, tags, archive, trash, reorder, restore a version):
    # per user, shared by the web and the API. Looser than creating: dragging or ticking a list is
    # a burst of small writes.
    'NOTES_EDIT_USER': (240, 60),
    # The editor's live preview, `POST /notes/preview/`: one render per pause in typing, session
    # bound and cheap. Over it the view answers 204 and the last preview stays.
    'NOTES_PREVIEW_USER': (120, 60),
    # The shared note pages (`/n/<code>`, issue #260, PR 4): every GET (page, raw, download, the
    # editor), per IP, charged *before* the code is looked up so made-up codes spend it too. Over
    # it a plain 429 page. A person reading a shared note stays far below it; a script guessing
    # codes (128 bits: it never will) or scraping one note does not.
    'NOTES_VIEW_IP': (120, 60),
    # Editing a note through an editable share link (a save and a ticked box), where the visitor
    # may have no account: per IP (strict, 30 per 10 minutes) and per link, across every IP
    # (looser: a note several people edit). Both charged after validation, like every Notes limit.
    'NOTES_LINK_EDIT_IP': (30, 10 * 60),
    'NOTES_LINK_EDIT_LINK': (120, 60 * 60),
    # The editor's live preview on an editable link, `POST /n/<code>/preview`: per IP. Over it the
    # view answers 204 and the last preview stays.
    'NOTES_LINK_PREVIEW_IP': (60, 60),
    # The password of a protected share link (issue #468: `POST /n/<code>/unlock` and the JWT API's
    # `POST /api/notes/shared/<code>/duplicate`), Short URLs' `SU_PASSWORD_*` split and for the same
    # reason: `NOTES_PASSWORD_IP` is strict and counts every attempt; `NOTES_PASSWORD_LINK` is a
    # looser ceiling per link, across every IP, that counts only *wrong* passwords (peeked before
    # the attempt, hit after it fails): one address can't use it up alone. Several can, and then the
    # right password waits too (at most the ten minutes): the price of bounding a spread-out guess.
    'NOTES_PASSWORD_IP': (15, 10 * 60),
    'NOTES_PASSWORD_LINK': (30, 10 * 60),
    # Abuse reports on a shared note (`/n/<code>/report`), the same split as Short URLs'
    # `SU_REPORT_*` and for the same reason (see its comment): `NOTES_REPORT_IP` is strict and
    # counts every submission; `NOTES_REPORT_NOTE` is a looser per-note ceiling, peeked before a
    # report is tried and hit only once one was created.
    'NOTES_REPORT_IP': (5, 60 * 60),
    'NOTES_REPORT_NOTE': (20, 60 * 60),
    # The Notes search endpoints (issue #260, PR 5: the search page, its list and a saved filter's
    # page), per user, charged *before* the query, as `TODO_SEARCH_USER` is and for the same reason:
    # a search scans the user's text columns with a regular expression, the one read that costs
    # real work. Saved-filter changes spend `NOTES_EDIT_USER`.
    'NOTES_SEARCH_USER': (60, 60),
    # The images of notes (issue #407), per user, shared by the web and the API, as To-do's
    # `TODO_UPLOAD_*`: `start` presigns an upload and creates a row, so it is bounded like a real
    # multi-file upload; `complete` is a free S3 HEAD even for an object that never arrived, so it
    # has its own looser rule, charged first.
    'NOTES_UPLOAD_USER': (120, 60),
    'NOTES_UPLOAD_COMPLETE_USER': (240, 60),
    # Showing an image on the owner's pages (one `<img>` request per image each time a page or the
    # preview is drawn, before the browser caches it) and downloading one: a redirect to a
    # presigned URL, so loose, like `TODO_THUMBNAIL_USER`.
    'NOTES_IMAGE_USER': (600, 60),
    # The images of a shared note (`/n/<code>/images/<id>`), per IP, charged *before* the code is
    # looked up. A page with 20 images is 20 hits, so much looser than `NOTES_VIEW_IP`.
    'NOTES_IMAGE_IP': (600, 60),
    # The Shrink button of a note's image: it queues one shrink on the `receipts` worker, so an
    # hourly budget, like `TODO_SHRINK_USER`. Charged after every refusal that needs no write.
    'NOTES_SHRINK_USER': (120, 3600),
    # -- world_time (issue #269): the World Time pages --
    # Every change (tabs, adding, renaming, removing and reordering locations, the home row): per
    # user. Each is a small row write; dragging rows is a burst of them.
    'WT_EDIT_USER': (240, 60),
    # The "Add a location" suggestions, `GET /time/search/`: one indexed prefix query (and a scan
    # of 32,000 short rows) per pause in typing, session bound. Over it the view answers 204 and
    # the last suggestions stay.
    'WT_SEARCH_USER': (120, 60),
    # The shared event page, `GET /w/<code>` (PR 2): per IP, charged *before* the code is looked
    # up so made-up codes spend it too. Over it a plain 429 page. Someone opening an event stays
    # far below it; a script guessing codes (128 bits: it never will) does not.
    'WT_VIEW_IP': (120, 60),
    # -- w9 (issue #360): W-9 Tracker --
    # Starting an upload, `POST /w9/upload/start/`: per user. A W-9 is one small file per vendor,
    # so an hour's 60 is far above real use (a batch of a few dozen) and well under a script's.
    'W9_UPLOAD_USER': (60, 60 * 60),
    # Completing one, `POST /w9/upload/<id>/complete/`: each call is an S3 HEAD even for an object
    # that never arrived (a W-9 whose object didn't land stays `uploaded=False`), so it is not
    # bounded by `start` and has its own, looser rule, charged first like Receipts'.
    'W9_UPLOAD_COMPLETE_USER': (240, 60),
    # Handing out a download or preview URL of a stored W-9 (they carry taxpayer ids): per user.
    'W9_DOWNLOAD_USER': (60, 60),
    # Reading a W-9 again, `POST /w9/<id>/reprocess/`: per user. Each costs `price_per_file` credits
    # and an AI call; charged after the checks that need no write (frozen, balance, state), so a
    # refused request spends none of it. Receipts' `RECEIPTS_REPROCESS_USER`.
    'W9_REPROCESS_USER': (30, 60 * 60),
    # Changing the accounting contacts (add, edit, delete, reorder), `/w9/settings/`: per user,
    # session bound, charged after the form validated so a refused one spends nothing.
    'W9_EDIT_USER': (240, 60),
    # Regenerating the address W-9s can be emailed to, `POST /w9/settings/regenerate/`: per user
    # (To-do's `TODO_REGENERATE_USER`), charged before anything changes.
    'W9_REGENERATE_USER': (5, 60 * 60),
    # Sending W-9s to accounting, `POST /w9/shares/new/` and a resend: per user, **one hit per
    # email queued** (like `QR_SHARE_EMAIL_USER`). 30 an hour is the most such emails an account
    # sends, not requests. Charged only once every other refusal has been made, and peeked first,
    # so a request that does not fit emails nobody and spends nothing.
    'W9_SEND_USER': (30, 60 * 60),
    # -- w9: the public page of a share (`/w9s/<code>`, issue #360 phase 4) --
    # Opening the page, per IP, charged *before* the code is looked up so made-up codes spend it
    # too. Over it a plain 429 page. A recipient opening a link stays far below it.
    'W9_SHARE_VIEW_IP': (120, 60),
    # Asking for the emailed code, `POST /w9s/<code>/code`: per IP, charged on every request
    # (before the code is looked up, whoever the address is), so nothing reveals whether the
    # address is a recipient. 30 an hour, not fewer: one accounting office sits behind a NAT and
    # several people there open several shares in an hour. The per-address daily cap of codes
    # (`EMAIL_VERIFICATION_START_EMAIL`, 20 a day) is per share (the code purpose is
    # `w9.share:<share id>`, so one leaked link can't use up an accountant's budget for other
    # owners' shares) and, with the resend cooldown, bounds the emails one address is sent.
    'W9_SHARE_CODE_IP': (30, 60 * 60),
    # Checking the typed code, `POST /w9s/<code>/verify`: per IP, on every attempt, plus the
    # verification row's own attempt limit (`CoreSettings.email_verification_max_attempts`, 5 a
    # code) and the two failures-only caps below. A stranger can burn a recipient's pending code
    # with wrong guesses; the recipient asks for a new one (bounded by the cooldown and the daily
    # cap) and nothing else is locked.
    'W9_SHARE_VERIFY_IP': (20, 10 * 60),
    # The ceilings on *failed* codes of one share, across every IP (peeked before checking, hit
    # only on a failure: the shape of `LOGIN_OTP_VERIFY_EMAIL_DAY`, so a right code never spends
    # what a wrong guess from elsewhere is limited by). Without them the binding limits are the
    # per-IP one (a few IPs get around it) and the row's 5 tries: 20 codes a day x 5 tries = 100
    # guesses a day against one address, ~1,400 over a 14-day share, ~0.14% of a 6-digit space,
    # for every recipient the guesser can name. W-9s carry taxpayer IDs, so:
    #   `_SHARE_EMAIL_DAY` (per share and lower-cased typed address, 20 failures a day): 20 / 10^6
    #     = 0.002% a day against one address, ~0.03% over 14 days; honest typos (a handful) never
    #     get near it.
    #   `_SHARE_DAY` (per share, any address, 100 failures a day): 100 / 10^6 = 0.01% a day however
    #     many addresses are tried, ~0.14% over 14 days, the most any number of guessers get at
    #     one share.
    # Over either the page gives the same neutral refusal as a wrong code (no hint which, and the
    # code is not even checked). **Trade-off, accepted:** whoever holds the link (an email
    # forwarded once) can use up a share's budget with wrong guesses, and the recipients then wait
    # for the day's window to pass; the owner can also send the W-9s again, which makes a new
    # share with a budget of its own.
    'W9_SHARE_VERIFY_SHARE_EMAIL_DAY': (20, 24 * 60 * 60),
    'W9_SHARE_VERIFY_SHARE_DAY': (100, 24 * 60 * 60),
    # A file's download, `GET /w9s/<code>/files/<id>` and the zip's: per IP, before the lookup.
    'W9_SHARE_DOWNLOAD_IP': (60, 60),
    # Starting the "download all" zip and polling its status, per IP (a poll every 2 s).
    'W9_SHARE_ZIP_IP': (120, 60),
    # -- w9: requesting a W-9 from a vendor (issue #360 phase 5b) --
    # Asking a vendor, `POST /w9/requests/new/`, and resending or editing a request: per user,
    # **one hit for the request plus one per email queued**. 30 an hour is the most such emails an
    # account sends (a request with an address is two hits, so 15 of them). Charged only once every
    # other refusal has been made, and peeked first, so a request that does not fit creates nothing.
    'W9_REQUEST_USER': (30, 60 * 60),
    # The vendor's page, `GET /w9r/<code>`, and its two upload endpoints: per IP, charged *before*
    # the code is looked up so made-up codes spend it too. Over it a plain 429 page (JSON for the
    # endpoints). A vendor uploading one file stays far below it.
    'W9_REQUEST_VIEW_IP': (120, 60),
    # Starting an upload through a request, `POST /w9r/<code>/upload/start`: per IP, charged after
    # the code is found and the file passed the checks that need no write. Each start takes one
    # of the *owner's* daily slots, so 20 an hour bounds what one visitor can make of it; a link
    # also allows `MAX_STARTS_PER_REQUEST` starts in all, and all request links together take at
    # most `W9Settings.max_request_files_per_day` slots, whoever the visitors are.
    'W9_REQUEST_UPLOAD_IP': (20, 60 * 60),
    # Reporting a request, `POST /w9r/<code>/report` (the QR share page's shape): the strict per-IP
    # rule counts every submission and is charged first; the per-request one is *peeked* before a
    # report is tried and *hit* only once one was created, so attempts that never become a report
    # can't lock genuine reporters out.
    'W9_REQUEST_REPORT_IP': (5, 60 * 60),
    'W9_REQUEST_REPORT_CODE': (20, 60 * 60),
    # Exports (issue #360, phase 5c), the twin of To-do's `TODO_EXPORT_*`, per user. "Download
    # files" charges credits and builds zip files of everything, so a handful an hour is plenty (a
    # refused or failed request spends none: it is charged only once the form is valid, right
    # before the export is created); opening the dialog reads every W-9 in the range to quote it,
    # so it is bounded too, loosely (the confirm peeks it before reading and spends a hit when it
    # refuses after reading); downloading a part is a redirect to a presigned URL, cheap but a
    # fresh URL per click; the free CSV walks every W-9 in the range, so ten a minute is plenty
    # for a human.
    'W9_EXPORT_FILES_USER': (5, 60 * 60),
    'W9_EXPORT_DIALOG_USER': (30, 60),
    'W9_EXPORT_DOWNLOAD_USER': (60, 60),
    'W9_EXPORT_CSV_USER': (10, 60),
    # -- file_transfer: anonymous sending (issue #55 phase 2) --
    'FT_ANON_UPLOAD_IP': (90, 60),
    'FT_ANON_CONFIRM_START_IP': (10, 60 * 60),
    'FT_ANON_CONFIRM_RESEND_IP': (10, 60 * 60),
    'FT_ANON_CONFIRM_CODE_IP': (20, 10 * 60),
    'FT_ANON_CONFIRM_LINK_IP': (30, 10 * 60),
    # -- file_transfer: logged-in sending --
    # Generous: a real multi-file upload legitimately calls this often in a short span.
    'FT_UPLOAD_USER': (120, 60),
    # Emails sent from an *existing* transfer, web dashboard and `/api/ft/` sharing one budget:
    # "Resend" to one recipient and "Add recipients". Both email the sender's free-text message,
    # so uncapped they turn our SES account into a spam cannon aimed at anyone (a transfer costs
    # one credit). It is charged one hit per *email* (a resend is 1, an add is one per new
    # address), after the request has passed every other check, so this is the most such emails
    # one account can send an hour: 30. The initial send is not counted (a transfer
    # costs a credit and is capped by the recipient limit). A real sender resends or adds a
    # handful of addresses per transfer. How many go to *one* address is bounded separately, by
    # the resend cooldown (`services.actions.RESEND_COOLDOWN`).
    'FT_RECIPIENT_EMAIL_USER': (30, 60 * 60),
    # -- file_transfer: a draft's photo album (issue #491), all per user --
    # Ticking and unticking the box. Strict: unticking and ticking again gives the photos whose
    # copies failed a new set of builds, and nobody changes their mind more often than this.
    'FT_ALBUM_TOGGLE_USER': (12, 10 * 60),
    # The order, the cover and what recipients can download. A burst of arrow keys is one call.
    'FT_ALBUM_EDIT_USER': (120, 60),
    # What the page asks while photos are prepared and after each batch of uploads; it backs off
    # from every 2 seconds, so a few tabs fit.
    'FT_ALBUM_STATE_USER': (120, 60),
    # Loose: the grid holds up to a hundred thumbnails, and reloads ask for them again.
    'FT_ALBUM_THUMB_USER': (600, 60),
    # -- file_transfer: public download page (`/t/<slug>/`) --
    'FT_DOWNLOAD_IP': (120, 60),
    # File previews (issue #311, `/t/<slug>/preview/<file id>/`), per IP, charged like the
    # download page's (before anything is looked up). Every preview the dialog opens, or steps
    # to with the arrow keys, is one request; text and media files each cost an S3 read or a
    # signature, and nothing is counted as a download. A person looking through a transfer of a
    # hundred photos stays well inside it; a script does not.
    'FT_PREVIEW_IP': (240, 60),
    # The photo album page (issue #491), per IP, charged before anything is looked up: the photos
    # and what the page asks while some are prepared. One visit is up to a hundred thumbnails and
    # as many low-res copies, and a family or an office may share an address.
    'FT_ALBUM_VIEW_IP': (1200, 60),
    # The Markdown message's preview (issue #356): one request each time the sender chooses
    # Preview. Per user for the signed-in pages, per IP for the anonymous send page; over either
    # the preview answers 204 and the pane says it is busy.
    'FT_PREVIEW_USER': (120, 60),
    'FT_PREVIEW_ANON_IP': (60, 60),
    # Password attempts (issue #53 code review, same split as login): `FT_UNLOCK_IP` stays a
    # strict, every-attempt-counts per-IP limit; `FT_UNLOCK_TRANSFER` becomes a looser per-transfer
    # ceiling that counts only *wrong* passwords, so a third party who merely knows (or guesses) a
    # transfer's slug can no longer lock the real recipient out of a transfer whose password they
    # actually have.
    'FT_UNLOCK_IP': (15, 10 * 60),
    'FT_UNLOCK_TRANSFER': (30, 10 * 60),
    # Anonymous sender's manage link (`/t/<slug>/manage/<token>/`): low legitimate traffic.
    'FT_MANAGE_IP': (30, 60 * 60),
    # -- file_transfer: abuse reports (issue #59) --
    # `FT_REPORT_IP`: strict, every submission counts -- a real visitor reports at most a
    # handful of transfers, ever. `FT_REPORT_TRANSFER`: looser, per-transfer ceiling so many
    # different IPs genuinely reporting the same abusive transfer don't get throttled by the IP
    # rule alone, while still bounding how many reports (and so admin noise / auto-hold triggers)
    # one transfer can accumulate per hour.
    'FT_REPORT_IP': (5, 60 * 60),
    'FT_REPORT_TRANSFER': (20, 60 * 60),
    # -- file_transfer: file requests (issue #306) --
    # Creating a request, per user, charged after the form validated (a refused one spends
    # nothing). A request costs nothing to create, so this is what keeps one account from
    # minting links (and, with "Only these people", invite emails) without bound; a real owner
    # creates a handful an hour at most. The invite emails it sends are *also* charged to
    # `FT_RECIPIENT_EMAIL_USER`, one hit each, before anything is created.
    'FT_REQUEST_CREATE_USER': (30, 60 * 60),
    # Every upload JSON call of a request link (`/t/<slug>/upload/...`: add a file, presign parts,
    # resume, complete, remove), per IP: the twin of `FT_ANON_UPLOAD_IP` (a multi-file upload
    # legitimately calls it often in a short span, a part batch at a time).
    'FT_REQUEST_UPLOAD_IP': (90, 60),
    # The same calls, per request across every IP, so one link can't be hammered from many
    # addresses at once (an anyone-with-the-link request has no other gate). Charged only after
    # the access check passed, so someone who may not use the link can't spend it. Sized for a
    # large batch: a small file is about three calls (add, part URLs, complete), so a 200-photo
    # wedding upload by a few guests in an hour is under 1,000 calls; 3,000 leaves room for
    # retries, resumes and several guests at once while still bounding one link.
    'FT_REQUEST_UPLOAD_TRANSFER': (3000, 60 * 60),
    # -- vendors (issue #360 phase 5e): the shared vendors API, `/api/vendors/` --
    # `GET /lookup` and `GET /suggest`, per user, charged once the typed name is valid (a `q` too
    # short to search answers `[]` and spends nothing). `lookup` runs a similarity pass over all of
    # the caller's vetted names, so a script looping on it is bounded; a person or a client typing
    # into a vendor field stays far below it. The other vendor endpoints have no rule: each is one
    # indexed read or write of the caller's own list.
    'VENDORS_LOOKUP_USER': (120, 60),
    # -- feedback (issue #82) --
    # Logged-in only, so keyed per user. Every submission emails every superuser, so without a cap
    # one account could flood the admins' inboxes; a real user sends a message or two, ever.
    'FEEDBACK_USER': (10, 60 * 60),
    # -- receipts (issue #98) --
    # All five are keyed per user (every receipts surface requires login) and shared between the
    # web pages and `/api/receipts/`, so one surface can't double the other's budget. Enforced at
    # the views/API, not in the services.
    # Starting an upload is one cheap row plus a presign, but a real multi-file drop calls it once
    # per file in a burst, and each file later costs an AI call; the daily per-user file cap in
    # `ReceiptsSettings` is the actual quota, this is only headroom against a scripted flood.
    'RECEIPTS_UPLOAD_USER': (120, 60),
    # `complete` runs one S3 HEAD per call and, for an object that never arrived, changes nothing --
    # so without a cap one started upload could be completed in a loop forever. Looser than
    # `start`: a legitimate client calls it once per file (plus a retry on 429), and a big
    # multi-file drop finishes its uploads in bursts, so this only has to stop a scripted loop.
    'RECEIPTS_UPLOAD_COMPLETE_USER': (240, 60),
    # Re-running extraction spends credits and an AI call every time, so a runaway client (or a
    # stuck "Re-run" button) should hit a wall long before it drains a balance.
    'RECEIPTS_REPROCESS_USER': (30, 60 * 60),
    # Moving a receipt's file to another product ("Move to W-9 Tracker", issue #360): one S3 read
    # and a copy that may cost the target's reading price; charged after the checks that need no
    # write (state, target, confirmed cost, balance), so a refused request spends none of it.
    'RECEIPTS_MOVE_USER': (30, 60 * 60),
    # The Crop & rotate dialog's "Auto-crop" button (issue #388): a stored-file read and an AI call
    # every time, and a credit when it finds the receipt. A person tries it a few times on a photo;
    # a script does not. Charged after every refusal that needs no write or AI call (the Trash, a
    # page that moved, a frozen account, too few credits, a changed price), so those spend none of
    # it. Auto-crop at upload is the pipeline's own and is bounded by the upload rules.
    'RECEIPTS_AUTOCROP_USER': (30, 60 * 60),
    # A receipt page's "Shrink file" button (issue #391): one shrink queued on the receipts worker
    # (a stored-file read and a child process). A person shrinks a few files by hand; the bulk
    # shrink below is the way to do many. Charged after every refusal that needs no write.
    'RECEIPTS_SHRINK_USER': (120, 60 * 60),
    # "Shrink all my receipt files" on the settings page: marks every file never shrunk and queues
    # them, a batch at a time. Once is the use; a couple an hour leaves room for a second try.
    'RECEIPTS_SHRINK_ALL_USER': (2, 60 * 60),
    # Merging receipts into one and splitting one apart (issue #383): a few rows and no storage
    # call, but each is a deliberate action; a re-read on top of a merge also spends
    # `RECEIPTS_REPROCESS_USER`. Charged after every refusal that needs no write.
    'RECEIPTS_MERGE_USER': (60, 60 * 60),
    # Putting the pages of a merged receipt in another order (the thumbnails' drag and drop, the
    # API and the CLI): one write of at most 20 rows, no storage call; a person drags a few times.
    # Charged after every refusal that needs no write; a no-op order spends nothing.
    'RECEIPTS_REORDER_USER': (120, 60),
    # The merge dialog's "will read" block, the picker's list and the CLI's quote: read-only, one
    # indexed query or two. Loose, charged after the request is parsed.
    'RECEIPTS_MERGE_VIEW_USER': (120, 60),
    # A CSV export walks every matching row; a handful an hour is plenty for a human.
    'RECEIPTS_EXPORT_USER': (10, 60 * 60),
    # A report (issue #351) is one aggregate query and a small file; the three downloads share
    # this budget, and a page of someone clicking through filters never reaches it.
    'RECEIPTS_REPORT_USER': (30, 60),
    # "Download files" (issue #315) charges credits and builds zip files of everything, so a
    # handful an hour is plenty (a refused or failed request spends none: it is charged only once
    # the form is valid, right before the export is created). Downloading a part is a redirect to
    # a presigned URL: cheap, but each click makes a fresh URL, so a loose per-minute cap.
    'RECEIPTS_EXPORT_FILES_USER': (5, 60 * 60),
    'RECEIPTS_EXPORT_DOWNLOAD_USER': (60, 60),
    # Opening the "Download files" dialog reads the whole filtered list to quote it (count, size,
    # parts, cost), so it is bounded too, loosely: a person opens it a few times a minute at most,
    # and over the limit the dialog says to wait instead of scanning again.
    'RECEIPTS_EXPORT_DIALOG_USER': (30, 60),
    # Regenerating retires the address and mints a new one; there is no legitimate reason to do it
    # more than a few times, and doing it in a loop only churns rows.
    'RECEIPTS_REGENERATE_USER': (5, 60 * 60),
}


# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
        # `accounts.User` has `name` and `email` (no username, first_name or last_name, which are
        # Django's defaults and would compare nothing but the email).
        'OPTIONS': {
            'user_attributes': ('name', 'email'),
        },
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
        'OPTIONS': {
            'min_length': 6,
        },
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True


# Default primary key field type
# https://docs.djangoproject.com/en/6.0/ref/settings/#default-auto-field
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/
# Every app keeps its static files namespaced under `<app>/static/<app>/`.
STATIC_URL = '/static/'
STATIC_ROOT = PROJECT_ROOT / 'staticfiles'
# WhiteNoise caches unhashed static files for 60 s; the web fonts get a year (config/static_headers.py).
WHITENOISE_ADD_HEADERS_FUNCTION = add_static_headers

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = PROJECT_ROOT / 'media'


# Authentication
AUTH_USER_MODEL = 'accounts.User'

AUTHENTICATION_BACKENDS = [
    'apps.accounts.backends.EmailBackend',
]

# Login URL for @login_required decorator
LOGIN_URL = 'accounts:login'

# "Sign in with Google" (issue #91), a server-side OpenID Connect authorization code flow
# (`apps.accounts.services.google_oauth`). All three come from the environment and are never
# committed; Google sign-in is enabled only when all three are non-empty -- leaving them empty
# (the default) hides the button and makes both routes redirect to the login page with a message,
# so an environment without a Google OAuth client (production, today) needs no code or config
# change. `GOOGLE_REDIRECT_URI` must match, character for character, an "Authorized redirect URI"
# of the OAuth client in Google Cloud, and be this site's `/auth/google/callback` (no trailing
# slash), e.g. `https://staging.ziptrigo.com/auth/google/callback`. A partial configuration is
# almost certainly a mistake, so `apps.accounts.checks` warns about it at startup.
GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID', '').strip()
GOOGLE_CLIENT_SECRET = os.getenv('GOOGLE_CLIENT_SECRET', '').strip()
GOOGLE_REDIRECT_URI = os.getenv('GOOGLE_REDIRECT_URI', '').strip()
# Native sign-in (issue #251): the Android app gets a Google ID token on the device and trades it at
# `POST /api/auth/google`. Its `aud` must be `GOOGLE_CLIENT_ID` (the web client, which is the app's
# Credential Manager `serverClientId`) or one of `GOOGLE_ANDROID_AUDIENCES` (extra audiences,
# comma-separated, added to the web client id, never replacing it). `GOOGLE_ANDROID_CLIENT_IDS`
# (comma-separated) pins the token's `azp`, the Android client that obtained it; empty means `azp` is
# not checked. The endpoint is on while at least one audience resolves (it needs neither the secret
# nor the redirect URI).
GOOGLE_ANDROID_AUDIENCES = [
    a.strip() for a in os.getenv('GOOGLE_ANDROID_AUDIENCES', '').split(',') if a.strip()
]
GOOGLE_ANDROID_CLIENT_IDS = [
    a.strip() for a in os.getenv('GOOGLE_ANDROID_CLIENT_IDS', '').split(',') if a.strip()
]

# "Sign in with Microsoft" (issue #156), a server-side OpenID Connect authorization code flow
# against the Microsoft identity platform (`apps.accounts.services.microsoft_oauth`). Same shape as
# Google's: all three come from the environment and are never committed, the feature is on only
# when all three are non-empty, and `apps.accounts.checks` warns about a partial configuration.
# `MICROSOFT_REDIRECT_URI` must match, character for character, a Web redirect URI of the app
# registration in the Microsoft Entra admin center, and be this site's `/auth/microsoft/callback`
# (no trailing slash). `MICROSOFT_TENANT` is the sign-in authority: `common` (the default: work or
# school and personal accounts), `consumers` (personal only), `organizations` (work or school only)
# or one Directory (tenant) ID; it has to agree with the app registration's supported account types.
MICROSOFT_CLIENT_ID = os.getenv('MICROSOFT_CLIENT_ID', '').strip()
MICROSOFT_CLIENT_SECRET = os.getenv('MICROSOFT_CLIENT_SECRET', '').strip()
MICROSOFT_REDIRECT_URI = os.getenv('MICROSOFT_REDIRECT_URI', '').strip()
MICROSOFT_TENANT = os.getenv('MICROSOFT_TENANT', '').strip() or 'common'

# Cloudflare Turnstile captcha on the register page (issue #117,
# `apps.accounts.services.captcha`). On only when both keys are set; leaving both empty (the
# default, and what pytest runs with) hides the widget and skips the check. A partial
# configuration is almost certainly a mistake, so `apps.accounts.checks` warns about it at startup.
# Cloudflare's test keys (always pass / always fail) work on any host, localhost included.
TURNSTILE_SITE_KEY = os.getenv('TURNSTILE_SITE_KEY', '').strip()
TURNSTILE_SECRET_KEY = os.getenv('TURNSTILE_SECRET_KEY', '').strip()

# Base URL used to build absolute links (emails, QR code redirects). It is printed on every tracked
# QR code (`<BASE_URL>/go/<code>`). The site moved from `app.ziptrigo.com` to `ziptrigo.com`
# (issue #430): codes printed before that point at the old host (see `LEGACY_BASE_URLS`; the forward from it
# was removed in #435); a printed code can't be changed, so neither can this.
BASE_URL = os.getenv('BASE_URL', 'http://localhost:8000')

# The old hosts (issue #430), comma-separated `scheme://host`, empty by default: deployed prod
# `https://app.ziptrigo.com`, staging `https://app-staging.ziptrigo.com`. Anything that
# *recognises* a link as this site's (the Markdown renderer, task references, the short URL loop
# check, referrer filtering) counts them too; anything that *builds* a link uses `BASE_URL` only.
# See `apps.core.hosts`.
LEGACY_BASE_URLS = [
    url.strip().rstrip('/')
    for url in os.getenv('LEGACY_BASE_URLS', '').split(',')
    if url.strip().rstrip('/')
]


def _env_date(name: str) -> date | None:
    value = os.getenv(name, '').strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ImproperlyConfigured(
            f'{name} must be an ISO date (YYYY-MM-DD), got {value!r}.'
        ) from None


# The host move notice (issue #430): the day the site moved and the day the old host stops
# forwarding. With both set and `LEGACY_BASE_URLS` non-empty, the QR codes and Short URLs
# dashboards tell owners of what was printed or shared earlier to reprint or share it again.
HOST_MOVED_ON = _env_date('HOST_MOVED_ON')
LEGACY_HOST_UNTIL = _env_date('LEGACY_HOST_UNTIL')

# Deployed behind nginx, which terminates TLS and always sets `X-Forwarded-Proto`. Without this,
# Django sees every request as plain HTTP, and the CSRF check rejects HTTPS form posts because their
# `Origin` (`https://...`) doesn't match. The site's own origin is trusted explicitly as well.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
_base_url = urlsplit(BASE_URL)
CSRF_TRUSTED_ORIGINS = [f'{_base_url.scheme}://{_base_url.netloc}']

# Only send the session and CSRF cookies over HTTPS when the site is served over HTTPS.
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = _base_url.scheme == 'https'

# Token lifetimes (hours). Email confirmation moved onto `apps.core.services.email_verification`
# (issue #58), which otherwise defaults to `CoreSettings.email_verification_validity_minutes` --
# this is passed as `start()`'s per-call `validity` override instead, to keep signup
# confirmation's historical lifetime unchanged (behaviour for existing users must not change).
EMAIL_CONFIRMATION_TOKEN_TTL_HOURS = int(os.getenv('EMAIL_CONFIRMATION_TOKEN_TTL_HOURS', '48'))
PASSWORD_RESET_TOKEN_TTL_HOURS = int(os.getenv('PASSWORD_RESET_TOKEN_TTL_HOURS', '4'))
# How long an emailed sign-in code and link (issue #295) stay valid, in minutes. Passed to
# `start(..., validity=...)`: short on purpose, since it signs someone in.
LOGIN_OTP_VALIDITY_MINUTES = int(os.getenv('LOGIN_OTP_VALIDITY_MINUTES', '10'))

# JWT signing for the `/api/` endpoints. Separate from `SECRET_KEY` so it can be rotated on its own.
JWT_SECRET = os.getenv('JWT_SECRET', 'change-me-in-production')
JWT_ALGORITHM = os.getenv('JWT_ALGORITHM', 'HS256')
JWT_EXP_DELTA_SECONDS = int(os.getenv('JWT_EXP_DELTA_SECONDS', str(14 * 24 * 3600)))
# Refresh tokens rotate (issue #252, `apps.accounts.services.refresh_tokens`): a refresh token that
# was already replaced may still be refreshed this many seconds later (an app and its widget racing
# on the same token); after that, using it revokes its whole family.
JWT_REFRESH_GRACE_SECONDS = int(os.getenv('JWT_REFRESH_GRACE_SECONDS', '60'))

# Production must not run on the development fallbacks above: anyone could forge sessions and
# JWTs signed with them.
if os.getenv('ENVIRONMENT') == 'prod':
    _insecure = insecure_secrets({'SECRET_KEY': SECRET_KEY, 'JWT_SECRET': JWT_SECRET})
    if _insecure:
        raise ImproperlyConfigured(
            f'Set real values for {", ".join(_insecure)} in production; '
            'they are missing or still placeholders.'
        )

# django-ninja-jwt settings
NINJA_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(seconds=JWT_EXP_DELTA_SECONDS),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=30),
    # ninja_jwt's own rotation/blacklist (its refresh view, the `token_blacklist` app) is unused:
    # `POST /api/auth/refresh` rotates through `apps.accounts.services.refresh_tokens`.
    'ROTATE_REFRESH_TOKENS': False,
    'BLACKLIST_AFTER_ROTATION': False,
    'UPDATE_LAST_LOGIN': False,
    'ALGORITHM': JWT_ALGORITHM,
    'SIGNING_KEY': JWT_SECRET,
    'VERIFYING_KEY': None,
    'AUDIENCE': None,
    'ISSUER': None,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'AUTH_HEADER_NAME': 'HTTP_AUTHORIZATION',
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'sub',
    'USER_AUTHENTICATION_RULE': 'ninja_jwt.authentication.default_user_authentication_rule',
    'AUTH_TOKEN_CLASSES': ('apps.accounts.tokens.CustomAccessToken',),
    'TOKEN_TYPE_CLAIM': 'token_type',
    'JTI_CLAIM': 'jti',
    'SLIDING_TOKEN_REFRESH_EXP_CLAIM': 'refresh_exp',
    'SLIDING_TOKEN_LIFETIME': timedelta(minutes=5),
    'SLIDING_TOKEN_REFRESH_LIFETIME': timedelta(days=1),
}


# Email settings
# Comma-separated list of email backends to use. Example: "console" or "ses,console".
EMAIL_BACKENDS = os.getenv('EMAIL_BACKENDS', '')

# Tests should not require external configuration.
if not EMAIL_BACKENDS and _RUNNING_TOOLING:
    EMAIL_BACKENDS = 'console'

AWS_REGION = os.getenv('AWS_REGION', 'us-east-1')
AWS_SES_SENDER = os.getenv('AWS_SES_SENDER', 'no-reply@ziptrigo.com')


# File transfer storage: a private S3 bucket per environment, with its own IAM user (both in the
# `infra` repo, `apps/ziptrigo`). Separate from the SES credentials (the default chain: IAM
# Roles Anywhere when deployed) because presigned URLs need a long-lived key, not temporary
# credentials that can expire before the URL does. In dev, point
# `FILE_TRANSFER_S3_ENDPOINT_URL` at Floci (`docker-compose.floci.yml`).
FILE_TRANSFER_S3_BUCKET = os.getenv('FILE_TRANSFER_S3_BUCKET', '')
FILE_TRANSFER_S3_REGION = os.getenv('FILE_TRANSFER_S3_REGION', AWS_REGION)
FILE_TRANSFER_S3_ENDPOINT_URL = os.getenv('FILE_TRANSFER_S3_ENDPOINT_URL') or None
FILE_TRANSFER_AWS_ACCESS_KEY_ID = os.getenv('FILE_TRANSFER_AWS_ACCESS_KEY_ID', '')
FILE_TRANSFER_AWS_SECRET_ACCESS_KEY = os.getenv('FILE_TRANSFER_AWS_SECRET_ACCESS_KEY', '')


# Like `SECRET_KEY` and `JWT_SECRET` above: production must not start without real storage
# credentials, or every upload would fail.
if os.getenv('ENVIRONMENT') == 'prod':
    _insecure = insecure_secrets(
        {
            'FILE_TRANSFER_AWS_ACCESS_KEY_ID': FILE_TRANSFER_AWS_ACCESS_KEY_ID,
            'FILE_TRANSFER_AWS_SECRET_ACCESS_KEY': FILE_TRANSFER_AWS_SECRET_ACCESS_KEY,
        }
    )
    if _insecure:
        raise ImproperlyConfigured(
            f'Set real values for {", ".join(_insecure)} in production; '
            'they are missing or still placeholders.'
        )


# Receipts (issue #98): AI extraction through an OpenAI-compatible, vision-capable API, and S3
# storage. `RECEIPTS_S3_BUCKET` is the *same* per-environment app bucket as
# `FILE_TRANSFER_S3_BUCKET` (every receipts key is under `receipts/`); the IAM user behind
# `RECEIPTS_AWS_*` is scoped to that prefix (both in the `infra` repo, `apps/ziptrigo`). In dev
# point `RECEIPTS_S3_ENDPOINT_URL` at Floci. Local and pytest need none of these (the AI and the
# storage are faked in tests); `ENVIRONMENT=prod` -- which includes staging -- refuses to start
# without them, below. There is deliberately no feature flag.
OPENAI_API_KEY = os.getenv('OPENAI_API_KEY', '')
# Unset: the OpenAI API itself. Set it to use any OpenAI-compatible server.
OPENAI_BASE_URL = os.getenv('OPENAI_BASE_URL', '')
OPENAI_RECEIPTS_MODEL = os.getenv('OPENAI_RECEIPTS_MODEL', '')
# Explicit HTTP timeout and a bounded number of the SDK's own quick retries; longer outages are
# retried by `apps.receipts.services.processing` with a backoff (`ReceiptsSettings.max_ai_attempts`).
RECEIPTS_AI_TIMEOUT_SECONDS = float(os.getenv('RECEIPTS_AI_TIMEOUT_SECONDS', '60'))
RECEIPTS_AI_MAX_RETRIES = int(os.getenv('RECEIPTS_AI_MAX_RETRIES', '2'))
# Auto-crop (issue #388) asks the AI where the receipt is in a photo: its own model (the reading
# model when unset) and a short timeout with no retries, since a late answer is worth nothing.
# Neither is required: without the AI, auto-crop is simply off.
# (`apps.receipts.services.ai.crop_model()` is the one place that falls back to the reading model.)
OPENAI_RECEIPTS_CROP_MODEL = os.getenv('OPENAI_RECEIPTS_CROP_MODEL', '')
RECEIPTS_CROP_AI_TIMEOUT_SECONDS = float(os.getenv('RECEIPTS_CROP_AI_TIMEOUT_SECONDS', '15'))
# The Crop & rotate dialog's Auto-crop button runs inside a web request, on a sync gunicorn worker
# (30 s timeout): a tighter budget for the sandboxed child and for the AI call, so the whole
# request (the S3 read, the child, the AI) stays well under it. One call at a time per process
# (`apps.receipts.services.autocrop.web_slot`).
RECEIPTS_CROP_WEB_CHILD_TIMEOUT_SECONDS = float(
    os.getenv('RECEIPTS_CROP_WEB_CHILD_TIMEOUT_SECONDS', '8')
)
RECEIPTS_CROP_WEB_AI_TIMEOUT_SECONDS = float(
    os.getenv('RECEIPTS_CROP_WEB_AI_TIMEOUT_SECONDS', '10')
)

# To-do (issue #183) reads a date, time and repeat rule out of a task title with the same API key
# and base URL (`apps.core.services.ai`), as you type, so it waits far less than Receipts does: a
# late answer is worth nothing, and a sync gunicorn worker (30 s timeout) is held for as long as the
# call lasts, so a short timeout, no SDK retries and one call at a time per process (see
# `apps.todo.services.parsing`). The model falls back to Receipts'. Not in the prod required-secrets check below: without a key the
# feature is simply off (`apps.todo.checks` warns when a key is set but no model resolves).
OPENAI_TODO_MODEL = os.getenv('OPENAI_TODO_MODEL') or OPENAI_RECEIPTS_MODEL
TODO_AI_TIMEOUT_SECONDS = float(os.getenv('TODO_AI_TIMEOUT_SECONDS', '6'))
TODO_AI_MAX_RETRIES = int(os.getenv('TODO_AI_MAX_RETRIES', '0'))

# Reading a stored receipt (PDF/image/HTML -> text and JPEGs) runs in a child process under a
# resource budget (address space on Linux, CPU seconds, a wall-clock timeout 2-3x the CPU one), so
# a hostile file can't make the `receipts` worker allocate until the container is OOM-killed (see
# `apps.receipts.services.documents`; `apps.receipts.checks` flags odd values). A worker
# running as root starts the child as `RECEIPTS_DOCUMENT_CHILD_USER` (empty: the worker's user).
# Off under pytest: unit tests prepare documents in-process and monkeypatch inside.
RECEIPTS_DOCUMENT_SANDBOX = os.getenv(
    'RECEIPTS_DOCUMENT_SANDBOX', 'False' if _RUNNING_TOOLING else 'True'
).lower() in ('true', '1')
RECEIPTS_DOCUMENT_MEMORY_MB = int(os.getenv('RECEIPTS_DOCUMENT_MEMORY_MB', '1024'))
RECEIPTS_DOCUMENT_CPU_SECONDS = float(os.getenv('RECEIPTS_DOCUMENT_CPU_SECONDS', '25'))
RECEIPTS_DOCUMENT_TIMEOUT_SECONDS = float(os.getenv('RECEIPTS_DOCUMENT_TIMEOUT_SECONDS', '60'))
RECEIPTS_DOCUMENT_CHILD_USER = os.getenv('RECEIPTS_DOCUMENT_CHILD_USER', 'nobody')

# Shrinking an image (issue #403: To-do's attachments, on the `receipts` queue's worker) decodes
# files strangers can send, so `apps.core.services.image_shrink_child` runs the engine in a child
# process under the same kind of budget as Receipts' documents: address space (Linux), CPU
# seconds, a wall-clock timeout, an unprivileged user when the worker is root. A file over the
# budget is refused for good; anything else that goes wrong is a failed shrink. Off under pytest:
# unit tests run the engine in-process. `apps.core.image_shrink_checks` flags odd values.
IMAGE_SHRINK_SANDBOX = os.getenv(
    'IMAGE_SHRINK_SANDBOX', 'False' if _RUNNING_TOOLING else 'True'
).lower() in ('true', '1')
IMAGE_SHRINK_MEMORY_MB = int(os.getenv('IMAGE_SHRINK_MEMORY_MB', '1024'))
IMAGE_SHRINK_CPU_SECONDS = float(os.getenv('IMAGE_SHRINK_CPU_SECONDS', '20'))
IMAGE_SHRINK_TIMEOUT_SECONDS = float(os.getenv('IMAGE_SHRINK_TIMEOUT_SECONDS', '45'))
IMAGE_SHRINK_CHILD_USER = os.getenv('IMAGE_SHRINK_CHILD_USER', 'nobody')

# W-9 Tracker (issue #360, phase 3b) reads an uploaded W-9 with the same API key and base URL
# (`apps.core.services.ai`), in the `receipts` queue's worker (the queue for slow document work).
# `OPENAI_W9_MODEL` falls back to Receipts' model. Not in the prod required-secrets check: without
# a key and a model reading is simply off and the user types the details (phase 3a's behaviour);
# `apps.w9.checks` warns (`w9.W002`) when a key is set but no model resolves.
OPENAI_W9_MODEL = os.getenv('OPENAI_W9_MODEL') or OPENAI_RECEIPTS_MODEL
W9_AI_TIMEOUT_SECONDS = float(os.getenv('W9_AI_TIMEOUT_SECONDS', '60'))
W9_AI_MAX_RETRIES = int(os.getenv('W9_AI_MAX_RETRIES', '1'))

# Preparing a W-9 file for the AI (PDF text or rendered pages, an image downscaled, HEIC to JPEG)
# runs in a child process under the same kind of resource budget as Receipts' (see
# `apps.w9.services.documents`; `apps.w9.checks` flags odd values). Off under pytest.
W9_DOCUMENT_SANDBOX = os.getenv(
    'W9_DOCUMENT_SANDBOX', 'False' if _RUNNING_TOOLING else 'True'
).lower() in ('true', '1')
W9_DOCUMENT_MEMORY_MB = int(os.getenv('W9_DOCUMENT_MEMORY_MB', '1024'))
W9_DOCUMENT_CPU_SECONDS = float(os.getenv('W9_DOCUMENT_CPU_SECONDS', '25'))
W9_DOCUMENT_TIMEOUT_SECONDS = float(os.getenv('W9_DOCUMENT_TIMEOUT_SECONDS', '60'))
W9_DOCUMENT_CHILD_USER = os.getenv('W9_DOCUMENT_CHILD_USER', 'nobody')

# File transfer's downsized previews of images and PDFs (issue #311) are decoded the same way, in a
# child process under a budget (`apps.file_transfer.services.renditions`; `rendition_render.py` is
# the child). The defaults match Receipts'. Off under pytest: unit tests reduce in-process.
FILE_TRANSFER_PREVIEW_SANDBOX = os.getenv(
    'FILE_TRANSFER_PREVIEW_SANDBOX', 'False' if _RUNNING_TOOLING else 'True'
).lower() in ('true', '1')
FILE_TRANSFER_PREVIEW_MEMORY_MB = int(os.getenv('FILE_TRANSFER_PREVIEW_MEMORY_MB', '1024'))
FILE_TRANSFER_PREVIEW_CPU_SECONDS = float(os.getenv('FILE_TRANSFER_PREVIEW_CPU_SECONDS', '25'))
FILE_TRANSFER_PREVIEW_TIMEOUT_SECONDS = float(
    os.getenv('FILE_TRANSFER_PREVIEW_TIMEOUT_SECONDS', '60')
)
FILE_TRANSFER_PREVIEW_CHILD_USER = os.getenv('FILE_TRANSFER_PREVIEW_CHILD_USER', 'nobody')
# The photos of an album (issue #491, `apps.file_transfer.services.album`) are processed by the same
# kind of child, with the settings above except for its memory: the server is tight, and the pixel
# limits of `album_render` were measured to fit under this.
FILE_TRANSFER_ALBUM_MEMORY_MB = int(os.getenv('FILE_TRANSFER_ALBUM_MEMORY_MB', '768'))

RECEIPTS_S3_BUCKET = os.getenv('RECEIPTS_S3_BUCKET', '')
RECEIPTS_S3_REGION = os.getenv('RECEIPTS_S3_REGION', AWS_REGION)
RECEIPTS_S3_ENDPOINT_URL = os.getenv('RECEIPTS_S3_ENDPOINT_URL') or None
RECEIPTS_AWS_ACCESS_KEY_ID = os.getenv('RECEIPTS_AWS_ACCESS_KEY_ID', '')
RECEIPTS_AWS_SECRET_ACCESS_KEY = os.getenv('RECEIPTS_AWS_SECRET_ACCESS_KEY', '')
# The address mail is received at: `receipts+<code>@<domain of this>`, e.g.
# `receipts@ziptrigo.com`, or `receipts-staging@ziptrigo.com` on staging.
RECEIPTS_INBOUND_ADDRESS = os.getenv('RECEIPTS_INBOUND_ADDRESS', 'receipts@ziptrigo.com')

if os.getenv('ENVIRONMENT') == 'prod':
    _insecure = insecure_secrets(
        {
            'OPENAI_API_KEY': OPENAI_API_KEY,
            'OPENAI_RECEIPTS_MODEL': OPENAI_RECEIPTS_MODEL,
            'RECEIPTS_S3_BUCKET': RECEIPTS_S3_BUCKET,
            'RECEIPTS_AWS_ACCESS_KEY_ID': RECEIPTS_AWS_ACCESS_KEY_ID,
            'RECEIPTS_AWS_SECRET_ACCESS_KEY': RECEIPTS_AWS_SECRET_ACCESS_KEY,
        }
    )
    if _insecure:
        raise ImproperlyConfigured(
            f'Set real values for {", ".join(_insecure)} in production; '
            'they are missing or still placeholders.'
        )


# To-do attachments (issue #184): S3 storage. `TODO_S3_BUCKET` is the *same* per-environment app
# bucket as `FILE_TRANSFER_S3_BUCKET` and `RECEIPTS_S3_BUCKET` (every key is under `todo/`); the
# IAM user behind `TODO_AWS_*` is scoped to that prefix (the `infra` repo, `apps/ziptrigo`,
# issue #185). In dev point `TODO_S3_ENDPOINT_URL` at Floci. Local and pytest need none of these
# (the storage is faked in tests); `ENVIRONMENT=prod` -- which includes staging -- refuses to start
# without the bucket and both keys, below.
TODO_S3_BUCKET = os.getenv('TODO_S3_BUCKET', '')
TODO_S3_REGION = os.getenv('TODO_S3_REGION', AWS_REGION)
TODO_S3_ENDPOINT_URL = os.getenv('TODO_S3_ENDPOINT_URL') or None
TODO_AWS_ACCESS_KEY_ID = os.getenv('TODO_AWS_ACCESS_KEY_ID', '')
TODO_AWS_SECRET_ACCESS_KEY = os.getenv('TODO_AWS_SECRET_ACCESS_KEY', '')
# W-9 Tracker (issue #360): S3 storage for the W-9 files, the same per-environment app bucket as the
# other products (every key is under `w9/`), through an IAM user scoped to that prefix. **Optional,
# unlike the other products'**: the infra side (the IAM scope for `w9/*`) doesn't exist yet, so the
# site must deploy without these. While `W9_S3_BUCKET` or either key is empty W-9 uploads are off
# (`apps.w9.services.storage.is_configured()`): the page says so and every upload endpoint refuses;
# the rest of W-9 Tracker (the lists, decisions, the vendor pages) works. In dev point
# `W9_S3_ENDPOINT_URL` at Floci. `apps.w9.checks` warns (`w9.W001`) about a partial configuration.
W9_S3_BUCKET = os.getenv('W9_S3_BUCKET', '')
W9_S3_REGION = os.getenv('W9_S3_REGION', AWS_REGION)
W9_S3_ENDPOINT_URL = os.getenv('W9_S3_ENDPOINT_URL') or None
W9_AWS_ACCESS_KEY_ID = os.getenv('W9_AWS_ACCESS_KEY_ID', '')
W9_AWS_SECRET_ACCESS_KEY = os.getenv('W9_AWS_SECRET_ACCESS_KEY', '')
# The address W-9s can be emailed to (issue #360, phase 5a): each user's is `w9+<code>@<this domain>`,
# and SES drops those messages under `w9/inbound/` in the bucket above (the SES rule and the IAM scope
# for `w9/inbound/*` and `w9/failed/*`: the `infra` repo). `w9@ziptrigo.com` in production,
# `w9-staging@ziptrigo.com` on staging. Not a required secret: the default is the production address.
# Everything about it is off while the storage above isn't set up.
W9_INBOUND_ADDRESS = os.getenv('W9_INBOUND_ADDRESS', 'w9@ziptrigo.com')
# The images of notes (issue #407): S3 storage, the same per-environment app bucket as the other
# products (every key is under `notes/`), through an IAM user scoped to that prefix (the `infra`
# repo). **Optional, like W-9 Tracker's**: while `NOTES_S3_BUCKET` or either key is empty, images
# are off (`apps.notes.services.storage.is_configured()`): the editor says so and every image
# endpoint refuses; the rest of Notes works. In dev point `NOTES_S3_ENDPOINT_URL` at Floci.
# `apps.notes.checks` warns (`notes.W001`) about a partial configuration.
NOTES_S3_BUCKET = os.getenv('NOTES_S3_BUCKET', '')
NOTES_S3_REGION = os.getenv('NOTES_S3_REGION', AWS_REGION)
NOTES_S3_ENDPOINT_URL = os.getenv('NOTES_S3_ENDPOINT_URL') or None
NOTES_AWS_ACCESS_KEY_ID = os.getenv('NOTES_AWS_ACCESS_KEY_ID', '')
NOTES_AWS_SECRET_ACCESS_KEY = os.getenv('NOTES_AWS_SECRET_ACCESS_KEY', '')
# The address tasks can be emailed to (issue #186): each user's is `todo+<code>@<this domain>`, and
# SES drops those messages under `todo/inbound/` in the bucket above (the SES rule: the `infra`
# repo, issue #185). `todo@ziptrigo.com` in production, `todo-staging@ziptrigo.com` on staging. Not
# a required secret: the default is the production address.
TODO_INBOUND_ADDRESS = os.getenv('TODO_INBOUND_ADDRESS', 'todo@ziptrigo.com')

if os.getenv('ENVIRONMENT') == 'prod':
    _insecure = insecure_secrets(
        {
            'TODO_S3_BUCKET': TODO_S3_BUCKET,
            'TODO_AWS_ACCESS_KEY_ID': TODO_AWS_ACCESS_KEY_ID,
            'TODO_AWS_SECRET_ACCESS_KEY': TODO_AWS_SECRET_ACCESS_KEY,
        }
    )
    if _insecure:
        raise ImproperlyConfigured(
            f'Set real values for {", ".join(_insecure)} in production; '
            'they are missing or still placeholders.'
        )


# Task queue: Django 6's built-in `django.tasks`, backed by `django_tasks_db` (an ORM-based
# backend; Django core only ships the Immediate/Dummy backends). One `worker` container runs
# `./manage.py db_worker` to execute queued tasks (emails, zip building, deleting a transfer's
# objects). Receipts has its own `receipts` queue, served by a second `db_worker --queue-name
# receipts,photos`, so slow AI/PDF work can't delay file transfer's emails and zip builds. `photos`
# (the copies a photo album makes) shares that worker at a lower priority, so a receipt never waits
# for more than one photo. Tests run everything inline via `ImmediateBackend` so they don't depend
# on a worker.
TASKS = {
    'default': {
        'BACKEND': (
            'django.tasks.backends.immediate.ImmediateBackend'
            if _RUNNING_TOOLING
            else 'django_tasks_db.DatabaseBackend'
        ),
        'QUEUES': ['default', 'receipts', 'photos'],
    }
}

# apps.core.scheduler: how often (seconds) a scheduler runner -- the `run_scheduler` management
# command's, or the thread `start_scheduler_thread()` starts inside each gunicorn worker -- checks
# for due jobs. Each job's own interval (in `JobSpec`) controls how often it actually runs.
SCHEDULER_TICK_SECONDS = int(os.getenv('SCHEDULER_TICK_SECONDS', '30'))

# Start `apps.core.scheduler.start_scheduler_thread()` inside every gunicorn worker (see
# `gunicorn.conf.py`). Off by default so a local checkout, `runserver` and pytest never run jobs.
SCHEDULER_ENABLED = os.getenv('SCHEDULER_ENABLED', 'False').lower() in ('true', '1')

# Everything goes to the console (the container logs). Django's own default config sends the
# `django` logger to a console handler that only runs with DEBUG=True and to `mail_admins`
# (`ADMINS` is empty), and because that logger has handlers, Python's last-resort stderr handler
# never fires: with DEBUG=False every unhandled view exception (`django.request`), `django.security`
# warning and so on was silently dropped. So `django` is redirected to our console handler
# (`propagate: False`: one line per record, also with DEBUG=True, where Django's handler would
# otherwise print it a second time through root), `apps` logs at INFO (scheduler lines, job logs,
# the rate limiter's "over limit" lines), and the root logger catches WARNING+ from everything
# else (`django_tasks` worker failures, `authlib`, `botocore`, ...). `apps` also stops at its own
# handler so root doesn't repeat it.
#
# Two `django` children are tuned. `django.request` is held at ERROR: Django logs *every* response
# >= 400 there at WARNING (each htmx 422, 429, API 4xx and bot 404), which would bury the real
# 500s, and gunicorn's access log already records those; ERROR keeps 5xx and unhandled exceptions
# (no handler of its own, it propagates to `django`'s). `django.security.DisallowedHost` fires at
# ERROR for every scanner sending a bad Host header, so it is dropped (the other
# `django.security.*` loggers still print). `django.server` (local `runserver` request lines) is
# re-declared with Django's own formatter, since configuring `django` resets that child logger.
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'plain': {'format': '%(levelname)s %(name)s: %(message)s'},
        'django.server': {
            '()': 'django.utils.log.ServerFormatter',
            'format': '[{server_time}] {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'},
        'django.server': {
            'class': 'logging.StreamHandler',
            'formatter': 'django.server',
        },
        'null': {'class': 'logging.NullHandler'},
    },
    'loggers': {
        'apps': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'django.request': {'level': 'ERROR'},
        'django.security.DisallowedHost': {'handlers': ['null'], 'propagate': False},
        'django.server': {'handlers': ['django.server'], 'level': 'INFO', 'propagate': False},
    },
    'root': {'handlers': ['console'], 'level': 'WARNING'},
}


# QR code settings
QR_CODE_REDIRECT_PATH = '/go/'

# Short URLs (issue #162): a short link is `<BASE_URL>/s/<code>`. Like `/go/`, the path is
# printed and shared, so it must never move.
SHORT_URL_PATH = '/s/'

# MaxMind GeoLite2-Country database (`.mmdb`) used to tell the country of a click
# (`apps.short_url.services.geoip`). Empty or a missing file: every country is "unknown" and
# `manage.py check` warns (`short_url.W001`); nothing else is affected. See README, "Short URLs".
GEOIP_PATH = os.getenv('GEOIP_PATH', '')

# Google Safe Browsing (Lookup API v4; `apps.short_url.services.safe_browsing`): every short link
# destination is checked when it is created or changed, and active links again every day. Unset,
# the check is skipped and `manage.py check` warns (`short_url.W002`); a failing API never blocks
# anything. The key comes from a Google Cloud project with the Safe Browsing API enabled.
SAFE_BROWSING_API_KEY = os.getenv('SAFE_BROWSING_API_KEY', '')
# A person is waiting on a create or an edit, so the call is short.
SAFE_BROWSING_TIMEOUT_SECONDS = float(os.getenv('SAFE_BROWSING_TIMEOUT_SECONDS', '3'))

# Web Push (issue #239; `apps.core.services.push`). The VAPID key pair identifies this site to the
# push services (Google's for Chrome, Mozilla's, Apple's): the public key is what browsers
# subscribe with, the private key signs every push. `VAPID_SUBJECT` is a `mailto:` (or `https:`)
# contact the push services can use about problems. All three come from the env file, one pair
# per environment (`./manage.py generate_vapid_keys`); while any is unset push is off (no button,
# `send_push` sends nothing) and `manage.py check` warns (`core.W020`). Changing the key pair
# invalidates every existing subscription: browsers must subscribe again.
VAPID_PUBLIC_KEY = os.getenv('VAPID_PUBLIC_KEY', '')
VAPID_PRIVATE_KEY = os.getenv('VAPID_PRIVATE_KEY', '')
VAPID_SUBJECT = os.getenv('VAPID_SUBJECT', '')
# A push is a POST to the push service; a slow one must not hold a queue worker for long.
PUSH_TIMEOUT_SECONDS = float(os.getenv('PUSH_TIMEOUT_SECONDS', '10'))


# Jazzmin configuration
JAZZMIN_SETTINGS = {
    'site_title': 'ZipTrigo Admin',
    'site_header': 'ZipTrigo Administration',
    'site_brand': 'ZipTrigo',
    'welcome_sign': 'ZipTrigo Admin',
    'copyright': 'ZipTrigo',
    'search_model': ['accounts.User'],
    'show_sidebar': True,
    'navigation_expanded': True,
    'default_icon_parents': 'fas fa-chevron-right',
    'default_icon_children': 'fas fa-arrow-right',
    # The modal shows the related object's page in an iframe, which `X_FRAME_OPTIONS = 'DENY'`
    # (Django's default, kept on purpose) blocks. Off, Django opens its usual popup window.
    'related_modal_active': False,
    'custom_css': 'core/css/jazzmin_custom.css',
    'custom_js': 'core/js/admin_theme_toggle.js',
    'user_avatar': None,
    'login_logo': 'core/images/logo_128x128.png',
    'site_logo': 'core/images/logo_128x128.png',
    'icons': {
        'accounts.User': 'fas fa-user-circle',
        'billing.CreditTransaction': 'fas fa-coins',
        'billing.CreditAccount': 'fas fa-wallet',
        'billing.PromoCode': 'fas fa-ticket-alt',
        'billing.PromoRedemption': 'fas fa-tags',
        'qr_code.QRCode': 'fas fa-qrcode',
        'core.ScheduledJob': 'fas fa-clock',
        'core.PushSubscription': 'fas fa-mobile-alt',
        'core.PushAction': 'fas fa-reply',
        'feedback.Feedback': 'fas fa-comment-dots',
        'file_transfer.Transfer': 'fas fa-paper-plane',
        'file_transfer.DownloadEvent': 'fas fa-download',
        'file_transfer.AlbumPhoto': 'fas fa-images',
        'file_transfer.FileTransferSettings': 'fas fa-sliders-h',
        'receipts.Receipt': 'fas fa-receipt',
        'receipts.ReceiptsAccount': 'fas fa-inbox',
        'receipts.ReceiptsSettings': 'fas fa-sliders-h',
        'w9.W9Form': 'fas fa-file-signature',
        'w9.W9Decision': 'fas fa-scale-balanced',
        'w9.W9Account': 'fas fa-inbox',
        'w9.W9Settings': 'fas fa-sliders-h',
        'notes.Note': 'fas fa-note-sticky',
        'notes.NoteImage': 'fas fa-image',
        'world_time.Tab': 'fas fa-earth-americas',
        'world_time.Event': 'fas fa-calendar-day',
        'world_time.City': 'fas fa-city',
        'world_time.CityData': 'fas fa-database',
        'world_time.WorldTimeAccount': 'fas fa-inbox',
        'world_time.WorldTimeSettings': 'fas fa-sliders-h',
        'notes.NotesAccount': 'fas fa-inbox',
        'notes.NotesSettings': 'fas fa-sliders-h',
        'notes.ShareLink': 'fas fa-link',
        'notes.NoteReport': 'fas fa-flag',
    },
    'topmenu_links': [
        {'name': 'Site', 'url': 'core:home'},
        {
            'name': 'Admin Tools',
            'url': 'custom_admin:admin_tools',
            # The tools page is superuser-only. No one is granted this permission (it doesn't
            # exist), so only a superuser, who has every permission, sees the link.
            'permissions': ['core.superuser_only'],
        },
    ],
}
