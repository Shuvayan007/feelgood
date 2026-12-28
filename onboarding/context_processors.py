from django.conf import settings

from . import access


def onboarding(request):
    """Tells templates whether to show the full navigation or only the onboarding one."""
    user = getattr(request, 'user', None)
    if not settings.ONBOARDING_GATE_ENABLED or user is None or not user.is_authenticated:
        return {}
    return {'onboarding_required': not access.is_onboarded(request, user)}
