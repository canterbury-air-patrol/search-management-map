"""Owner-confirmed token replacement and independent retirement."""

from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from assets.tests import AssetsHelpers
from smm.tests import SMMTestUsers

from .models import APIToken, TokenEvent
from .test_helpers import create_api_token


@override_settings(TOKEN_DEFAULT_DAYS=3, TOKEN_MAX_DAYS=7)
class RotationTests(TestCase):
    """Verify lost responses cannot silently retire the active device."""

    def setUp(self):
        self.users = SMMTestUsers()
        self.client = self.users.client1
        self.raw, self.old = create_api_token(self.users.user1, scope_type='asset', description='boat',
                                              asset=AssetsHelpers(self.users).create_asset(), can_write=True, can_read=False)
        self.rotate_url = f'/tokens/{self.old.pk}/rotate/'

    def test_preview_lifetime(self):
        """Keep short lifetimes and cap longer ones at the default or maximum."""
        now = timezone.now()
        for original_days, default_days, expected_days in ((1, 3, 1), (5, 3, 3), (10, None, 7)):
            with self.subTest(original_days=original_days), self.settings(TOKEN_DEFAULT_DAYS=default_days):
                self.old.expires = self.old.created + timedelta(days=original_days)
                self.old.save(update_fields=['expires'])
                with patch('tokens.views.timezone.now', return_value=now):
                    preview = self.client.get(self.rotate_url).json()
                self.assertEqual(preview['expires'], (now + timedelta(days=expected_days)).isoformat())

    def test_preview_and_validation(self):
        """Preview, cancellation and invalid expiry must preserve the original."""
        self.assertEqual(self.users.client2.get(self.rotate_url).status_code, 403)
        preview = self.client.get(self.rotate_url).json()
        self.assertTrue(preview['expires'])
        self.assertEqual(self.client.post(self.rotate_url, {'confirm': 'no'}, HTTP_IDEMPOTENCY_KEY='key').status_code, 400)
        self.assertEqual(self.client.post(self.rotate_url, {'confirm': 'yes'}).status_code, 400)
        bad = (timezone.now() + timedelta(days=9)).isoformat()
        self.assertEqual(self.client.post(self.rotate_url, {'confirm': 'yes', 'expires': bad}, HTTP_IDEMPOTENCY_KEY='key').status_code, 400)
        self.assertEqual(APIToken.objects.count(), 1)
        self.assertEqual(APIToken.lookup(self.raw), self.old)

    def test_cutover(self):
        """Retry a confirmed rotation without revealing the new secret twice."""
        data = {'confirm': 'yes', 'expires': self.client.get(self.rotate_url).json()['expires'], 'scope_type': 'global'}
        first = self.client.post(self.rotate_url, data, HTTP_IDEMPOTENCY_KEY='key')
        self.assertEqual(first.status_code, 201)
        new = APIToken.lookup(first.json()['token'])
        self.assertEqual(new.asset, self.old.asset)
        self.assertEqual(new.description, 'boat')
        self.assertEqual(new.scope_type, 'asset')
        self.assertTrue(new.can_write)
        self.assertFalse(new.can_read)
        APIToken.objects.filter(pk=self.old.pk).update(name='renamed')
        retry = self.client.post(self.rotate_url, data, HTTP_IDEMPOTENCY_KEY='key').json()
        self.assertNotIn('token', retry)
        self.assertEqual(retry['id'], new.pk)
        self.assertEqual(APIToken.objects.count(), 2)
        self.assertEqual(TokenEvent.objects.get(action='rotated').details['replacement_id'], new.pk)
        self.assertEqual(APIToken.lookup(self.raw), self.old)
        self.client.post(f'/tokens/{self.old.pk}/revoke/')
        self.assertIsNone(APIToken.lookup(self.raw))
        self.assertEqual(APIToken.lookup(first.json()['token']), new)
        self.assertEqual(self.client.post(self.rotate_url, data, HTTP_IDEMPOTENCY_KEY='next').status_code, 403)
