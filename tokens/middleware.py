"""
Middleware for authenticating requests with API tokens.
"""

from django.http import HttpResponse

from .models import APIToken


class TokenAuthMiddleware:  # pylint: disable=too-few-public-methods
    """
    Resolve API tokens from request headers or URL query strings.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        raw_token = self._extract_token(request)
        if raw_token:
            token = APIToken.lookup(raw_token)
            if token:
                request.user = token.owner
                request.api_token = token
                if token.can_write or token.can_admin:
                    request._dont_enforce_csrf_checks = True
            else:
                request.api_token = None
                request._invalid_token = True
                return HttpResponse(status=401)
        else:
            request.api_token = None
        return self.get_response(request)

    @staticmethod
    def _extract_token(request):
        auth = request.META.get('HTTP_AUTHORIZATION', '')
        if auth.startswith('Bearer '):
            return auth[7:]

        api_key = request.META.get('HTTP_X_API_KEY', '')
        if api_key:
            return api_key

        url_token = request.GET.get('token')
        if url_token:
            return url_token

        return None
