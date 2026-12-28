"""The access policy: the one place that decides what a signed-in user may reach.

A signed-in user who has not completed the onboarding questionnaire (including everyone
who is under 18, and everyone whose eligibility is still unconfirmed) can only reach:

* **authentication**: sign in, register, sign out, token refresh;
* **onboarding**: the onboarding pages, the onboarding chat and ``/api/onboarding/*``;
* **review and correction**: the profile page and ``/api/profile/`` (not the read contract
  for other applications, which is ``/api/profile/v1/``).

Everything else is blocked by default, so a new route is protected unless someone
deliberately adds it to the lists below. The Django admin has its own login and staff
permissions and is not part of the user-facing app, so it is exempt.

Blocked requests are answered consistently:

* ``/api/...``: ``403`` JSON, ``code`` ``onboarding_required`` (or ``ineligible`` for
  someone who declared they are under 18) with a pointer to where to continue;
* pages: a redirect to the onboarding conversation, or to the introduction when there is
  none yet. The page they asked for is remembered so they can be sent there afterwards.

The middleware resolves the user the same way the API does (a valid bearer token wins over
the session cookie), so JWT clients and the browser are held to the same rule.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.urls import Resolver404, resolve, reverse
from django.utils.http import url_has_allowed_host_and_scheme
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

from .conversation import active_conversation
from .services import UNDERAGE, ProfileService

logger = logging.getLogger(__name__)

EXEMPT_NAMESPACES = frozenset({'admin'})

AUTH_ROUTES = frozenset({
    'login', 'register', 'logout',
    'api_register', 'api_login', 'api_logout', 'api_token_refresh',
})

ONBOARDING_ROUTES = frozenset({
    # pages
    'onboarding', 'onboarding_start', 'onboarding_eligibility', 'onboarding_chat',
    'onboarding_review', 'onboarding_confirm', 'onboarding_done', 'onboarding_answer',
    # API
    'api_onboarding_state', 'api_onboarding_questionnaire', 'api_onboarding_review',
    'api_onboarding_answer', 'api_onboarding_section_skip', 'api_onboarding_section_decline',
    'api_onboarding_draft_confirm', 'api_onboarding_draft', 'api_onboarding_complete',
    'api_onboarding_conversation', 'api_onboarding_chat',
    # reviewing and correcting one's own profile
    'profile', 'api_profile',
})

SESSION_NEXT_KEY = 'post_onboarding_next'
_MAX_NEXT_LENGTH = 512


class Route(str, Enum):
    EXEMPT = 'exempt'
    AUTH = 'auth'
    ONBOARDING = 'onboarding'
    PROTECTED = 'protected'


def classify(match) -> Route:
    """Default deny: only routes named in the lists above are anything but PROTECTED."""
    if match is None:
        return Route.PROTECTED
    if match.namespaces and match.namespaces[0] in EXEMPT_NAMESPACES:
        return Route.EXEMPT
    if match.view_name in AUTH_ROUTES:
        return Route.AUTH
    if match.view_name in ONBOARDING_ROUTES:
        return Route.ONBOARDING
    return Route.PROTECTED


def is_api_request(request) -> bool:
    return request.path_info.startswith('/api/')


# ── who is asking ───────────────────────────────────────────────

_INVALID = object()


def _bearer_user(request):
    """The user a valid bearer token names, ``None`` if there is no bearer token, or
    ``_INVALID`` if there is one that DRF will reject (so DRF answers 401, not us)."""
    try:
        result = JWTAuthentication().authenticate(request)
    except AuthenticationFailed:
        return _INVALID
    return None if result is None else result[0]


def acting_user(request):
    """The authenticated user this request acts as, or ``None``."""
    if is_api_request(request):
        bearer = _bearer_user(request)
        if bearer is _INVALID:
            return None
        if bearer is not None:
            return bearer
    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated:
        return user
    return None


def is_onboarded(request, user) -> bool:
    """Whether ``user`` has completed onboarding, computed once per request."""
    cache = request.__dict__.setdefault('_onboarding_status', {})
    if user.pk not in cache:
        cache[user.pk] = ProfileService(user).is_onboarded()
    return cache[user.pk]


def forget_status(request) -> None:
    """Drop the per-request cache after something in this request changed the answer."""
    request.__dict__.pop('_onboarding_status', None)


# ── the decision ────────────────────────────────────────────────

@dataclass(frozen=True)
class Verdict:
    allowed: bool
    user: object = None


ALLOW = Verdict(True)


def check(request) -> Verdict:
    if not settings.ONBOARDING_GATE_ENABLED:
        return ALLOW
    if classify(request.resolver_match) is not Route.PROTECTED:
        return ALLOW
    user = acting_user(request)
    if user is None or is_onboarded(request, user):
        return ALLOW
    return Verdict(False, user)


# ── answering a blocked request ─────────────────────────────────

def entry_url(user) -> str:
    """Where an incomplete user goes to continue. Never creates anything."""
    if ProfileService(user).eligibility() != UNDERAGE and active_conversation(user) is not None:
        return reverse('onboarding_chat')
    return reverse('onboarding')


def links(user) -> dict[str, str]:
    return {
        'onboarding': reverse('onboarding'),
        'chat': reverse('onboarding_chat'),
        'continue': entry_url(user),
        'state': reverse('api_onboarding_state'),
        'conversation': reverse('api_onboarding_conversation'),
        'profile': reverse('api_profile'),
    }


def gate_payload(user) -> dict:
    info = summary(user)
    ineligible = info['eligibility']['status'] == UNDERAGE
    return {
        'detail': (
            info['eligibility']['message'] if ineligible
            else 'Finish the onboarding questionnaire to use this part of Feel Good.'
        ),
        'code': 'ineligible' if ineligible else 'onboarding_required',
        'onboarding': info,
    }


def remember_destination(request) -> None:
    """Remember a blocked page so the user can be taken there once they have finished."""
    if request.method != 'GET' or not hasattr(request, 'session'):
        return
    path = request.get_full_path()
    if safe_local_url(request, path):
        request.session[SESSION_NEXT_KEY] = path


def safe_local_url(request, url) -> bool:
    """An absolute path on this site (``/x``). Anything else, including bare words that
    ``redirect()`` would try to resolve as a URL name, is not usable as a return address."""
    return bool(
        isinstance(url, str) and url.startswith('/') and not url.startswith('//')
        and len(url) <= _MAX_NEXT_LENGTH
        and url_has_allowed_host_and_scheme(
            url, allowed_hosts={request.get_host()}, require_https=request.is_secure(),
        )
    )


def pop_destination(request) -> str | None:
    """The page the user was heading to before being sent to onboarding, if still safe."""
    if not hasattr(request, 'session'):
        return None
    url = request.session.pop(SESSION_NEXT_KEY, None)
    if not safe_local_url(request, url):
        return None
    if classify_path(url) is not Route.PROTECTED:
        return None  # onboarding or auth pages are not a useful place to "return" to
    return url


def classify_path(path: str) -> Route:
    try:
        return classify(resolve(path.split('?', 1)[0]))
    except Resolver404:
        return Route.PROTECTED


def blocked_response(request, user):
    logger.info(
        'onboarding.gate.blocked user=%s route=%s',
        user.pk, getattr(request.resolver_match, 'view_name', None),
    )
    if is_api_request(request):
        response = JsonResponse(gate_payload(user), status=403)
        response['Cache-Control'] = 'no-store'
        return response
    remember_destination(request)
    return HttpResponseRedirect(entry_url(user))


def after_sign_in_url(request, user, requested=None) -> str:
    """Where to send someone who has just signed in or registered."""
    wanted = requested if requested and safe_local_url(request, requested) else None
    kind = classify_path(wanted) if wanted else None
    if kind is Route.AUTH:
        wanted, kind = None, None  # never bounce someone back to the sign-in page
    if is_onboarded(request, user):
        return wanted or reverse('dashboard')
    if kind is Route.PROTECTED:
        request.session[SESSION_NEXT_KEY] = wanted
    return entry_url(user)


def summary(user) -> dict:
    """Onboarding status for API clients: where the user is and where to go next."""
    state = ProfileService(user).state()
    conversation = active_conversation(user)
    return {
        'status': state['status'],
        'complete': state['complete'],
        'eligibility': state['eligibility'],
        'next_action': state['resume']['next_action'],
        'progress': state['progress'],
        'conversation_id': conversation.pk if conversation is not None else None,
        'links': links(user),
    }
