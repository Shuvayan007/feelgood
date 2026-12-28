"""Request-level protections that apply to every view, API or page."""
from django.conf import settings
from django.http import HttpResponse, JsonResponse


class RequestSizeLimitMiddleware:
    """Refuse an oversized request body before anything reads it.

    Django's own ``DATA_UPLOAD_MAX_MEMORY_SIZE`` only guards bodies read through
    ``request.body`` and form parsing; the REST framework's JSON parser streams the body in
    whole, so without this a single huge request would be loaded into memory. The limit
    (``settings.REQUEST_MAX_BYTES``) is far above anything the app sends: a chat message is
    capped at a few thousand characters by its own rules.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        maximum = settings.REQUEST_MAX_BYTES
        try:
            length = int(request.META.get('CONTENT_LENGTH') or 0)
        except (TypeError, ValueError):
            length = 0
        if length > maximum:
            if request.path.startswith('/api/'):
                return JsonResponse(
                    {
                        'detail': 'The request is too large.',
                        'code': 'payload_too_large',
                        'max_bytes': maximum,
                    },
                    status=413,
                )
            return HttpResponse('The request is too large.', status=413, content_type='text/plain')
        return self.get_response(request)


class NoStoreMiddleware:
    """API responses and signed-in pages hold personal data (answers, messages, memories):
    tell browsers and proxies not to keep a copy, so nothing is left behind to be shown
    after sign-out or from a shared cache. A view that sets its own ``Cache-Control`` keeps it.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if 'Cache-Control' in response:
            return response
        user = getattr(request, 'user', None)
        if request.path.startswith('/api/') or (user is not None and user.is_authenticated):
            response['Cache-Control'] = 'no-store'
        return response
