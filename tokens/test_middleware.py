"""
Tests for token authentication middleware.
"""

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from django.urls import resolve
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

    def test_write_only_inspection_requires_the_actual_view(self):
        """Another token-enabled route may reuse the inspection URL name."""
        raw, _ = create_api_token(self.user, can_read=False, can_write=True)
        request = self.factory.get('/mission/1/details/', HTTP_X_API_KEY=raw)
        match = resolve(request.path_info)
        match.url_name = 'token_info'
        with patch('tokens.middleware.resolve', return_value=match):
            response = TokenAuthMiddleware(self.fail)(request)
        self.assertEqual(response.status_code, 403)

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

    def test_successful_token_auth_records_first_use(self):
        """
        Successful token authentication records the first use timestamp.
        """
        raw, token = create_api_token(self.user)
        used_at = timezone.now()
        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')

        with patch('tokens.middleware.timezone.now', return_value=used_at):
            request = self.call_middleware(request)

        token.refresh_from_db()
        self.assertEqual(token.last_used, used_at)
        self.assertEqual(request.api_token.last_used, used_at)

    def test_successful_token_auth_updates_stale_last_use(self):
        """
        Successful token authentication refreshes stale last-used timestamps.
        """
        used_at = timezone.now()
        stale_last_used = used_at - timedelta(seconds=60)
        raw, token = create_api_token(self.user, last_used=stale_last_used)
        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')

        with patch('tokens.middleware.timezone.now', return_value=used_at):
            request = self.call_middleware(request)

        token.refresh_from_db()
        self.assertEqual(token.last_used, used_at)
        self.assertEqual(request.api_token.last_used, used_at)

    def test_concurrent_refresh_preserves_newer_last_use(self):
        """A slow request cannot overwrite a more recent authentication."""
        raw, token = create_api_token(self.user)
        earlier = timezone.now()
        newer = earlier + timedelta(seconds=1)
        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        with patch('tokens.middleware.timezone.now', return_value=newer):
            self.call_middleware(request)
        delayed = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        with (
            patch('tokens.middleware.APIToken.lookup', return_value=token),
            patch('tokens.middleware.timezone.now', return_value=earlier),
        ):
            delayed = self.call_middleware(delayed)
        self.assertEqual(delayed.api_token.last_used, newer)
        token.refresh_from_db()
        self.assertEqual(token.last_used, newer)

    def test_successful_token_auth_keeps_recent_last_use(self):
        """
        Successful token authentication avoids frequent last-used writes.
        """
        used_at = timezone.now()
        recent_last_used = used_at - timedelta(seconds=30)
        raw, token = create_api_token(self.user, last_used=recent_last_used)
        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')

        with patch('tokens.middleware.timezone.now', return_value=used_at):
            request = self.call_middleware(request)

        token.refresh_from_db()
        self.assertEqual(token.last_used, recent_last_used)
        self.assertEqual(request.api_token.last_used, recent_last_used)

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
        raw, token = create_api_token(self.user, revoked=True)

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)
        token.refresh_from_db()
        self.assertIsNone(token.last_used)

    def test_expired_token_sets_invalid_sentinel(self):
        """
        Expired tokens are rejected instead of authenticating the request.
        """
        raw, token = create_api_token(
            self.user,
            expires=timezone.now() - timedelta(seconds=1),
        )

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)
        token.refresh_from_db()
        self.assertIsNone(token.last_used)

    def test_inactive_owner_token_sets_invalid_sentinel(self):
        """
        Tokens owned by inactive users are rejected.
        """
        raw, token = create_api_token(self.user)
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        request = self.factory.get('/mission/1/details/', HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assert_token_rejected(request)
        token.refresh_from_db()
        self.assertIsNone(token.last_used)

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
