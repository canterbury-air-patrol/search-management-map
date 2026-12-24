"""Token lifetime configuration, expiry boundaries and retries."""

from datetime import timedelta, timezone as tz
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import TestCase, override_settings
from django.utils import timezone

from smm.tests import SMMTestUsers

from .models import APIToken
from .policy import lifetime_days


class LifetimeTests(TestCase):
    """Test policy using session requests."""

    @classmethod
    def setUpTestData(cls):
        cls.users = SMMTestUsers()

    def issue(self, **fields):
        """Issue or retry the same device request."""
        return self.users.client1.post('/tokens/', {'name': 'device', 'scope_type': 'global', **fields},
                                       HTTP_IDEMPOTENCY_KEY='device')

    def test_settings(self):
        """Only whole days in range and consistent limits are allowed."""
        self.assertEqual(lifetime_days({}), (None, None))
        self.assertEqual(lifetime_days({'TOKEN_MAX_DAYS': '36500'}), (None, 36500))
        for value in ('', '0', '-1', '36501', '1.5', '1_0', '+10', ' 10', '10 ', '１０'):
            with self.subTest(value=value), self.assertRaises(ImproperlyConfigured):
                lifetime_days({'TOKEN_MAX_DAYS': value})
        with self.assertRaises(ImproperlyConfigured):
            lifetime_days({'TOKEN_DEFAULT_DAYS': '3', 'TOKEN_MAX_DAYS': '2'})

    @override_settings(TOKEN_DEFAULT_DAYS=None, TOKEN_MAX_DAYS=None)
    def test_unbounded(self):
        """Existing deployments retain non-expiring credentials."""
        first = self.issue().json()
        self.assertIsNone(first['expires'])
        with override_settings(TOKEN_MAX_DAYS=1):
            retry = self.issue()
            self.assertEqual(retry.status_code, 200)
            self.assertIsNone(retry.json()['expires'])
            self.assertIsNone(APIToken.lookup(first['token']).expires)

    @override_settings(TOKEN_DEFAULT_DAYS=2, TOKEN_MAX_DAYS=7)
    def test_unkeyed_default(self):
        """The default takes precedence over the maximum without a retry key."""
        now = timezone.now()
        with patch('tokens.views.timezone.now', return_value=now):
            response = self.users.client1.post('/tokens/', {'name': 'device', 'scope_type': 'global'})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['expires'], (now + timedelta(days=2)).isoformat())

    @override_settings(TOKEN_DEFAULT_DAYS=2, TOKEN_MAX_DAYS=7)
    def test_explicit_expiry_after_limit_change(self):
        """A tighter maximum rejects retries without shortening the issued credential."""
        expires = timezone.now() + timedelta(days=5)
        first = self.issue(expires=expires.isoformat())
        self.assertEqual(first.status_code, 201)
        with override_settings(TOKEN_MAX_DAYS=3):
            self.assertEqual(self.issue(expires=expires.isoformat()).status_code, 400)
            self.assertEqual(APIToken.lookup(first.json()['token']).expires, expires)
        self.assertEqual(APIToken.objects.count(), 1)

    @override_settings(TOKEN_DEFAULT_DAYS=None, TOKEN_MAX_DAYS=7)
    def test_max_only(self):
        """A maximum alone also caps credentials without an explicit expiry."""
        now = timezone.now()
        with patch('tokens.views.timezone.now', return_value=now):
            self.assertEqual(self.issue().json()['expires'], (now + timedelta(days=7)).isoformat())

    @override_settings(TOKEN_DEFAULT_DAYS=2, TOKEN_MAX_DAYS=None)
    def test_default_retry(self):
        """A relative lifetime must not change retry identity."""
        now = timezone.now()
        with patch('tokens.views.timezone.now', return_value=now):
            first = self.issue().json()
        self.assertEqual(first['expires'], (now + timedelta(days=2)).isoformat())
        with override_settings(TOKEN_DEFAULT_DAYS=1):
            retry = self.issue().json()
        self.assertEqual(retry['expires'], first['expires'])
        self.assertNotIn('token', retry)

    @override_settings(TOKEN_MAX_DAYS=7)
    def test_maximum(self):
        """An invalid expiry leaves the key available at the exact limit."""
        now = timezone.now()
        limit = (now + timedelta(days=7)).astimezone(tz(timedelta(hours=13)))
        with patch('tokens.views.timezone.now', return_value=now):
            self.assertEqual(self.issue(expires=(limit + timedelta(microseconds=1)).isoformat()).status_code, 400)
            self.assertEqual(self.issue(expires=limit.isoformat()).status_code, 201)
        self.assertEqual(APIToken.objects.get().expires, limit)
