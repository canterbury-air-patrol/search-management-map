"""
Middleware for authenticating requests with API tokens.

GIS clients can use short-lived, read-only mission tokens on KML URLs.
Configure servers and proxies to redact the token parameter from logs.
"""

from datetime import timedelta

from django.http import HttpResponse, HttpResponseForbidden
from django.urls import Resolver404, resolve
from django.utils import timezone

from .errors import api_error
from .helpers import SAFE_METHODS, is_token_auth_allowed
from .models import SCOPE_MISSION, APIToken
from .views import TokenInfoView


LAST_USED_UPDATE_INTERVAL = timedelta(minutes=1)
MAX_QUERY_STRING_TOKEN_LIFETIME = timedelta(days=7)
QUERY_STRING_TOKEN_URL_NAMES = frozenset((
    'point_labels_all_kml',
    'search_completed_kml',
    'search_inprogress_kml',
    'search_notstarted_kml',
    'user_lines_all_kml',
    'user_polygons_all_kml',
))


def token_unauthorized_response():
    """
    Return a Bearer challenge for rejected API token credentials.
    """
    response = HttpResponse(status=401)
    response['WWW-Authenticate'] = 'Bearer'
    return response


class TokenAuthMiddleware:  # pylint: disable=too-few-public-methods
    """
    Authenticate API tokens only for views that check their permissions.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.api_token = None
        raw_token, from_query = self._extract_token(request)
        if raw_token is None:
            response = self.get_response(request)
            return api_error(response) if request.path_info.startswith('/tokens/') else response

        token = APIToken.lookup(raw_token)
        if token is None:
            request._invalid_token = True
            return api_error(token_unauthorized_response())

        if not self._allowed(request, token, from_query):
            return api_error(HttpResponseForbidden())

        request.api_token = token
        request.user = token.owner
        # Authentication counts even if the view later denies resource access.
        self._record_token_use(token)
        if token.can_write:
            request._dont_enforce_csrf_checks = True

        response = api_error(self.get_response(request))
        if from_query:
            response['Cache-Control'] = 'no-store'
            response['Referrer-Policy'] = 'no-referrer'
        return response

    @staticmethod
    def _allowed(request, token, from_query):
        """
        Check the resolved view before granting token identity or CSRF exemption.
        """
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return False
        if 'admin' in match.app_names or not is_token_auth_allowed(match.func, request.method):
            return False
        if request.method in SAFE_METHODS:
            inspecting_grant = getattr(match.func, 'view_class', None) is TokenInfoView and request.method == 'GET' and token.can_write
            if not token.can_read and not inspecting_grant:
                return False
        elif not token.can_write:
            return False
        return not from_query or TokenAuthMiddleware._query_token_allowed(token, match, request.method)

    @staticmethod
    def _query_token_allowed(token, match, method):
        """
        Limit URL credentials to short-lived read-only links for one mission.
        """
        if method not in ('GET', 'HEAD') or match.url_name not in QUERY_STRING_TOKEN_URL_NAMES:
            return False
        if token.scope_type != SCOPE_MISSION or str(token.mission_id) != str(match.kwargs.get('mission_id')):
            return False
        if token.can_write or token.can_admin or token.expires is None:
            return False
        return token.expires <= token.created + MAX_QUERY_STRING_TOKEN_LIFETIME

    @staticmethod
    def _extract_token(request):
        """
        Return the credential and whether it came from the URL.
        Only None means absent. Empty credentials must still be rejected.
        """
        auth = request.META.get('HTTP_AUTHORIZATION', '')
        parts = auth.split(maxsplit=1)
        if parts and parts[0].lower() == 'bearer':
            return parts[1].strip() if len(parts) == 2 else '', False
        if 'HTTP_X_API_KEY' in request.META:
            return request.META['HTTP_X_API_KEY'], False
        return request.GET.get('token'), True

    @staticmethod
    def _record_token_use(token):
        """
        Persist a token last-used timestamp when the stored value is stale.
        """
        now = timezone.now()
        if token.last_used is not None and now - token.last_used < LAST_USED_UPDATE_INTERVAL:
            return

        # A concurrent request may have refreshed the timestamp since lookup.
        if APIToken.objects.filter(pk=token.pk, last_used=token.last_used).update(last_used=now):
            token.last_used = now
        else:
            # Read the winning timestamp only on contention. The row may have been deleted.
            token.last_used = APIToken.objects.filter(pk=token.pk).values_list('last_used', flat=True).first()
