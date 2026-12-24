"""Retention and retry invariants for token maintenance."""

from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.test import TestCase
from django.utils import timezone

from smm.tests import SMMTestUsers

from .models import APIToken, TokenEvent
from .test_helpers import create_api_token


def run_command(name, **options):
    """Capture the operator-visible report."""
    output = StringIO()
    call_command(name, stdout=output, **options)
    return output.getvalue()


class MaintenanceTests(TestCase):
    """Retention is measured from revocation or expiry, never issuance."""

    def setUp(self):
        self.users = SMMTestUsers()

    def test_boundaries(self):
        """Preview and apply agree, including undated legacy revocations."""
        now = timezone.now()
        cutoff = now - timedelta(days=30)
        old = cutoff - timedelta(seconds=1)
        raw, expired = create_api_token(self.users.user1, expires=old)
        create_api_token(self.users.user1, revoked=True, revoked_at=old)
        create_api_token(self.users.user1, revoked=True)
        create_api_token(self.users.user1, revoked=True, revoked_at=cutoff)
        create_api_token(self.users.user1, expires=cutoff)
        create_api_token(self.users.user1, expires=now + timedelta(days=1))
        create_api_token(self.users.user2)
        _, other = create_api_token(self.users.user2, expires=now)
        report = run_command('list_retired_tokens', owner=self.users.user1.pk)
        self.assertIn('Total: 5', report)
        self.assertNotIn(other.prefix, report)
        self.assertIn(other.prefix, run_command('list_retired_tokens'))
        self.assertIn(expired.prefix, report)
        self.assertNotIn(raw, report)
        self.assertNotIn(expired.key, report)
        with patch('django.utils.timezone.now', return_value=now):
            with self.assertRaises(CommandError):
                run_command('cleanup_tokens', days=0, apply=True)
            self.assertIn('Would delete 2', run_command('cleanup_tokens', days=30))
            self.assertEqual(APIToken.objects.count(), 8)
            self.assertIn('Deleted 2', run_command('cleanup_tokens', days=30, apply=True))
            self.assertIn('Deleted 0', run_command('cleanup_tokens', days=30, apply=True))
        self.assertFalse(APIToken.objects.filter(pk=expired.pk).exists())
        self.assertEqual(TokenEvent.objects.filter(action='cleaned').count(), 2)
        self.assertEqual(APIToken.objects.count(), 6)

    def test_explicit_arguments(self):
        """Reject abbreviated deletion flags and excessive retention periods."""
        with self.assertRaises(CommandError):
            call_command('cleanup_tokens', '--days', '30', '--a')
        with self.assertRaises(CommandError):
            run_command('cleanup_tokens', days=36501, apply=True)

    @patch('tokens.management.commands.cleanup_tokens.BATCH_SIZE', 2)
    def test_batches(self):
        """Preserve recent revocations and audit each deletion across owners and batches."""
        old = timezone.now() - timedelta(days=40)
        owners = (self.users.user1, self.users.user2, self.users.user1)
        expired = [create_api_token(owner, expires=old)[1] for owner in owners]
        _, recent = create_api_token(self.users.user2, expires=old, revoked=True, revoked_at=timezone.now())
        self.assertIn('Deleted 3', run_command('cleanup_tokens', days=30, apply=True))
        self.assertEqual(APIToken.objects.get(), recent)
        events = TokenEvent.objects.filter(action='cleaned').values_list('token_id', 'owner_id')
        self.assertCountEqual(events, [(token.pk, token.owner_id) for token in expired])

    def test_audit_failure(self):
        """A failed audit insert rolls back deletion of the batch."""
        _, expired = create_api_token(self.users.user1, expires=timezone.now() - timedelta(days=40))
        with patch.object(TokenEvent.objects, 'bulk_create', side_effect=RuntimeError('audit failed')):
            with self.assertRaisesRegex(RuntimeError, 'audit failed'):
                run_command('cleanup_tokens', days=30, apply=True)
        self.assertTrue(APIToken.objects.filter(pk=expired.pk).exists())

    def test_retry_after_cleanup(self):
        """The original reservation must outlive the credential."""
        post = self.users.client1.post
        data = {'name': 'tracker', 'scope_type': 'global'}
        token_id = post('/tokens/', data, HTTP_IDEMPOTENCY_KEY='one').json()['id']
        post(f'/tokens/{token_id}/revoke/')
        with patch('django.utils.timezone.now', return_value=timezone.now() + timedelta(days=31)):
            run_command('cleanup_tokens', days=30, apply=True)
        self.assertEqual(post('/tokens/', data, HTTP_IDEMPOTENCY_KEY='one').status_code, 410)
        self.assertFalse(APIToken.objects.exists())
        self.assertTrue(TokenEvent.objects.filter(token_id=token_id, action='created').exists())
