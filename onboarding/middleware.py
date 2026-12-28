from . import access


class OnboardingAccessMiddleware:
    """Applies ``onboarding.access`` to every request once its view is known.

    Runs in ``process_view`` (after URL resolution, so the route name is available) and
    after the authentication middleware, so session users are already attached.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        verdict = access.check(request)
        if verdict.allowed:
            return None
        return access.blocked_response(request, verdict.user)
