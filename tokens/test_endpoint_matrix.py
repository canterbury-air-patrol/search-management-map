"""Check the published token contract against Django routing and middleware."""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import URLResolver, get_resolver, resolve

from .helpers import SAFE_METHODS, is_token_auth_allowed
from .middleware import QUERY_STRING_TOKEN_URL_NAMES
from .test_helpers import create_api_token


def supported_methods(match, url):
    """Return application methods, excluding Django's implicit HEAD and OPTIONS."""
    view = getattr(match.func, 'view_class', None)
    if view:
        methods = {method.upper() for method in view.http_method_names
                   if method not in ('head', 'options') and hasattr(view, method)}
        if match.url_name in QUERY_STRING_TOKEN_URL_NAMES and 'GET' in methods and 'head' in view.http_method_names:
            methods.add('HEAD')
        return methods

    # Probe Django's method decorators before login. Some views build their
    # own 405 response inside login_required, so give them a signed-in user.
    request = RequestFactory().options(url)
    request.user = AnonymousUser()
    if match.url_name in ('asset_status_values_list', 'token_list', 'token_revoke_all'):
        request.user = get_user_model()(pk=1)
    response = match.func(request, *match.args, **match.kwargs)
    if response.status_code == 405:
        return {method.strip() for method in response['Allow'].split(',')}

    # Rotation checks ownership before the method. Legacy views can accept
    # extra verbs. Include only supported operations for these views.
    if match.url_name in ('find_next_search', 'upload_typhoonh_data', 'token_rotate'):
        return {'GET', 'POST'}
    if match.url_name in QUERY_STRING_TOKEN_URL_NAMES:
        return {'GET', 'HEAD'}
    return {'GET'}


def application_routes(resolver, prefix='/'):
    """Normalize named URL captures to the placeholders in the reference."""
    for route in resolver.url_patterns:
        path = prefix + str(route.pattern).strip('^$')
        if isinstance(route, URLResolver):
            if path not in ('/admin/', '/accounts/'):
                yield from application_routes(route, path)
        else:
            yield re.sub(r'\(\?P<(\w+)>[^)]+\)', r'{\1}', path), route


def expand_path(path):
    """Expand each bracketed list of alternatives, including nested products."""
    match = re.search(r'\[([^]]+)\]', path)
    if match:
        for choice in match[1].split(','):
            yield from expand_path(path[:match.start()] + choice + path[match.end():])
    else:
        yield path


def documented_operations():
    """Read paths, methods and token eligibility directly from the published tables."""
    document = Path(settings.BASE_DIR, 'docs', 'token-endpoints.md')
    session_only = False
    for line in document.read_text(encoding='utf-8').splitlines():
        if line.startswith('## '):
            session_only = line == '## Session only'
        if line.startswith('| `/'):
            _, path, methods, *_ = line.split('|')
            for url in expand_path(path.strip(' `')):
                for method in methods.strip().split(', '):
                    yield url, method, not session_only


def example_url(path):
    """Use a syntactically valid value even when no such record exists."""
    return re.sub(r'{\w+}', '1', path)


class EndpointReferenceTests(SimpleTestCase):
    """A new path or handler needs an explicit decision in the reference."""

    def test_registered_operations(self):
        """Check actual resolution too, so a broad pattern cannot shadow a view."""
        registered = set()
        for path, route in application_routes(get_resolver()):
            with self.subTest(path=path):
                url = example_url(path)
                match = resolve(url)
                self.assertIs(match.func, route.callback)
                for method in supported_methods(match, url):
                    registered.add((path, method, is_token_auth_allowed(route.callback, method)))
        self.assertCountEqual(documented_operations(), registered)


class EndpointMiddlewareTests(TestCase):
    """Exercise credential rejection before any view can act on the sample IDs."""

    def test_credentials_across_routes(self):
        """Invalid tokens never fall back to a session, even on session-only paths."""
        owner = get_user_model().objects.create_user('matrix')
        reader, _ = create_api_token(owner)
        writer, _ = create_api_token(owner, can_read=False, can_write=True)
        admin, _ = create_api_token(owner, can_write=True, can_admin=True)
        disabled, _ = create_api_token(owner, can_read=False, can_write=False)
        self.client.force_login(owner)
        for path, method, allowed in documented_operations():
            with self.subTest(path=path, method=method):
                url = example_url(path)
                response = self.client.generic(method, url, HTTP_AUTHORIZATION='Bearer invalid')
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response['WWW-Authenticate'], 'Bearer')
                raw = writer if method in SAFE_METHODS else reader
                if path == '/tokens/current/':
                    raw = disabled
                response = self.client.generic(method, url, HTTP_X_API_KEY=raw if allowed else admin)
                self.assertEqual(response.status_code, 403)
        self.assertEqual(self.client.get('/mission/list/').json(), {'missions': []})
