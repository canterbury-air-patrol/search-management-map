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

    def assert_token_rejected(self, request):
        """
        Rejected credentials must trigger a challenge before the view runs.
        """
        called = False

        def get_response(_request):
            nonlocal called
            called = True
            return _request

        response = TokenAuthMiddleware(get_response)(request)

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer')
        self.assertFalse(called)
        self.assertIsNone(getattr(request, 'api_token'))
        self.assertTrue(getattr(request, '_invalid_token'))

    def test_invalid_and_empty_credentials_are_rejected(self):
        """
        Every supported transport rejects invalid and explicitly empty credentials.
        """
        path = '/mission/1/details/'
        for raw in ('invalid', ''):
            with self.subTest(transport='Bearer', raw=raw):
                self.assert_token_rejected(self.factory.get(path, HTTP_AUTHORIZATION=f'Bearer {raw}'))
            with self.subTest(transport='X-API-Key', raw=raw):
                self.assert_token_rejected(self.factory.get(path, HTTP_X_API_KEY=raw))
            with self.subTest(transport='query', raw=raw):
                self.assert_token_rejected(self.factory.get(path, {'token': raw}))

    def test_revoked_token_sets_invalid_sentinel(self):
        """
        Revoked tokens are rejected instead of authenticating the request.
        """
        raw, _token = create_api_token(self.user, revoked=True)

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)

    def test_expired_token_sets_invalid_sentinel(self):
        """
        Expired tokens are rejected instead of authenticating the request.
        """
        raw, _token = create_api_token(
            self.user,
            expires=timezone.now() - timedelta(seconds=1),
        )

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)

    def test_inactive_owner_token_sets_invalid_sentinel(self):
        """
        Tokens owned by inactive users are rejected.
        """
        raw, _token = create_api_token(self.user)
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)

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
