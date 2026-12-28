"""Check the published token contract against Django routing and middleware."""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import URLResolver, get_resolver, resolve
from django.views import View

from .helpers import SAFE_METHODS, is_token_auth_allowed
from .middleware import QUERY_STRING_TOKEN_URL_NAMES
from .test_helpers import create_api_token


def supported_methods(match):
    """Include implicit HEAD only for the documented KML operations."""
    view = match.func.view_class
    methods = {method.upper() for method in view.http_method_names
               if method not in ('head', 'options') and hasattr(view, method)}
    if match.url_name in QUERY_STRING_TOKEN_URL_NAMES and 'GET' in methods and 'head' in view.http_method_names:
        methods.add('HEAD')
    return methods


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
                self.assertTrue(issubclass(match.func.view_class, View))
                for method in supported_methods(match):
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
