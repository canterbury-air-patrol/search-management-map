"""
Tests for token authentication middleware.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.utils import timezone

from .middleware import TokenAuthMiddleware
from .test_helpers import create_api_token


class TokenAuthMiddlewareTestCase(TestCase):
    """
    Tests for resolving raw API tokens from incoming requests.
    """
    def setUp(self):
        self.factory = RequestFactory()
        self.user = get_user_model().objects.create_user('token-user')

    def call_middleware(self, request):
        """
        Run the middleware and return the request passed through it.
        """
        seen = {}

        def get_response(inner_request):
            seen['request'] = inner_request
            return inner_request

        response = TokenAuthMiddleware(get_response)(request)
        self.assertEqual(response, request)
        return seen['request']

    def test_bearer_token_authenticates_request(self):
        """
        Authorization bearer tokens set request.user and request.api_token.
        """
        raw, token = create_api_token(self.user, can_write=True)
        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')

        request = self.call_middleware(request)

        self.assertEqual(request.user, self.user)
        self.assertEqual(request.api_token, token)
        self.assertTrue(getattr(request, '_dont_enforce_csrf_checks'))

    def test_api_key_header_authenticates_request(self):
        """
        X-API-Key tokens are accepted for clients without bearer support.
        """
        raw, token = create_api_token(self.user)
        request = self.factory.get('/mission/1/details/', HTTP_X_API_KEY=raw)

        request = self.call_middleware(request)

        self.assertEqual(request.user, self.user)
        self.assertEqual(request.api_token, token)

    def test_invalid_token_sets_invalid_sentinel(self):
        """
        Invalid tokens are rejected instead of falling through as anonymous.
        """
        response, called, request = self.rejected_token_request('invalid')

        self.assertEqual(response.status_code, 401)
        self.assertFalse(called)
        self.assertIsNone(getattr(request, 'api_token'))
        self.assertTrue(getattr(request, '_invalid_token'))

    def rejected_token_request(self, raw):
        """
        Run middleware with a raw token expected to be rejected.
        """
        called = False

        def get_response(_request):
            nonlocal called
            called = True
            return _request

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')

        response = TokenAuthMiddleware(get_response)(request)

        return response, called, request

    def test_revoked_token_sets_invalid_sentinel(self):
        """
        Revoked tokens are rejected instead of authenticating the request.
        """
        raw, _token = create_api_token(self.user, revoked=True)

        response, called, request = self.rejected_token_request(raw)

        self.assertEqual(response.status_code, 401)
        self.assertFalse(called)
        self.assertIsNone(getattr(request, 'api_token'))
        self.assertTrue(getattr(request, '_invalid_token'))

    def test_expired_token_sets_invalid_sentinel(self):
        """
        Expired tokens are rejected instead of authenticating the request.
        """
        raw, _token = create_api_token(
            self.user,
            expires=timezone.now() - timedelta(seconds=1),
        )

        response, called, request = self.rejected_token_request(raw)

        self.assertEqual(response.status_code, 401)
        self.assertFalse(called)
        self.assertIsNone(getattr(request, 'api_token'))
        self.assertTrue(getattr(request, '_invalid_token'))

    def test_missing_token_leaves_request_without_token(self):
        """
        Requests without API credentials do not get an invalid-token sentinel.
        """
        request = self.factory.get('/mission/1/details/')

        request = self.call_middleware(request)

        self.assertIsNone(request.api_token)
        self.assertFalse(hasattr(request, '_invalid_token'))

    def test_post_body_token_is_ignored(self):
        """
        URL tokens are read from GET only, not from POST bodies.
        """
        raw, _token = create_api_token(self.user)
        request = self.factory.post('/mission/1/details/', {'token': raw})

        request = self.call_middleware(request)

        self.assertIsNone(request.api_token)
        self.assertFalse(hasattr(request, '_invalid_token'))
