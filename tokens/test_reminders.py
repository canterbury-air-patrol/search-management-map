"""Delivery tests use Django's in-memory mailbox."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from io import StringIO
from smtplib import SMTPException
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command, CommandError
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from organization.models import Organization

from .management.commands.remind_token_expiry import notify
from .test_helpers import create_api_token


class ReminderTests(TestCase):
    """Check boundaries and dispatch decisions independently of the scheduler."""

    def setUp(self):
        self.user = get_user_model().objects.create_user('owner', email='owner@example.org')
        self.now = datetime.fromisoformat('2030-01-02T00:00:00+13:00')
        self.raw, self.token = create_api_token(self.user, expires=self.now + timedelta(days=7))

    def send(self, days=7, stderr=None):
        """Simulate a daily run at a fixed instant."""
        with patch('django.utils.timezone.now', return_value=self.now):
            call_command('remind_token_expiry', days=days, stdout=StringIO(), stderr=stderr or StringIO())

    def test_window(self):
        """Only eligible tokens trigger one delivery per window and expiry."""
        for delta in (None, timedelta(), timedelta(days=7, seconds=1)):
            create_api_token(self.user, expires=self.now + delta if delta is not None else None)
        create_api_token(self.user, revoked=True, expires=self.token.expires)
        self.send()
        self.send()
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.user.email])
        self.assertIn(self.token.prefix, message.body)
        self.assertNotIn(self.raw, message.body)
        self.assertNotIn(self.token.key, message.body)
        self.token.expires -= timedelta(days=1)
        self.token.save()
        self.send()
        self.send(6)
        self.assertEqual(len(mail.outbox), 3)

    def test_failed_delivery(self):
        """A retry after a transport failure still sends the reminder."""
        with patch('tokens.management.commands.remind_token_expiry.send_mail', return_value=0), self.assertRaises(CommandError):
            self.send()
        self.send()
        self.assertEqual(len(mail.outbox), 1)

    def test_dispatch_recheck(self):
        """A previously selected ID is no longer sufficient for delivery."""
        self.token.revoked = True
        self.token.save()
        with patch('django.utils.timezone.now', return_value=self.now):
            self.assertFalse(notify(self.token.pk, 7))
        self.token.revoked = False
        self.token.save()
        with patch('django.utils.timezone.now', return_value=self.token.expires):
            self.assertFalse(notify(self.token.pk, 7))
        self.assertFalse(mail.outbox)

    def test_deleted_organization(self):
        """A soft-deleted scope cannot be used or rotated."""
        org = Organization.objects.create(name='Removed', creator=self.user, deleted=self.now)
        self.token.scope_type = 'org'
        self.token.organization = org
        self.token.save()
        self.send()
        self.assertFalse(mail.outbox)

    def test_ineligible_owner(self):
        """Recheck the owner even when the token remains live."""
        self.user.is_active = False
        self.user.save()
        self.send()
        self.user.is_active = True
        self.user.email = ''
        self.user.save()
        self.send()
        self.assertFalse(mail.outbox)

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend')
    def test_smtp_timeout(self):
        """Bound socket waits while respecting shorter configured timeouts."""
        for days, configured, expected in ((7, None, 10), (8, 2, 2)):
            with self.settings(EMAIL_TIMEOUT=configured), patch('tokens.management.commands.remind_token_expiry.send_mail') as send:
                self.send(days)
                self.assertEqual(send.call_args.kwargs['connection'].timeout, expected)
        with self.settings(EMAIL_TIMEOUT=float('inf')), self.assertRaisesMessage(CommandError, 'EMAIL_TIMEOUT'):
            self.send(9)

    def test_partial_failure(self):
        """Report only safe identifiers and retry only the failed message."""
        other = get_user_model().objects.create_user('other', email='other@example.org')
        create_api_token(other, expires=self.token.expires)
        errors = StringIO()

        def deliver(subject, message, sender, recipients, **kwargs):
            if recipients == [self.user.email]:
                raise SMTPException(f'Rejected {self.user.email}')
            return mail.send_mail(subject, message, sender, recipients, **kwargs)

        with patch('tokens.management.commands.remind_token_expiry.send_mail', side_effect=deliver), self.assertRaises(CommandError):
            self.send(stderr=errors)
        self.assertEqual(errors.getvalue().strip(), f'Token {self.token.pk} reminder failed (SMTPException)')
        self.assertEqual([message.to for message in mail.outbox], [[other.email]])
        self.send()
        self.assertEqual([message.to for message in mail.outbox], [[other.email], [self.user.email]])


class ReminderLockTests(TransactionTestCase):
    """Exercise dispatch from independent database connections."""

    def setUp(self):
        self.owner = get_user_model().objects.create_user('owner', email='owner@example.org')
        self.org = Organization.objects.create(name='Live', creator=self.owner)
        _, self.token = create_api_token(self.owner, scope_type='org', organization=self.org, expires=timezone.now() + timedelta(days=1))

    @skipUnlessDBFeature('has_select_for_update_skip_locked')
    def test_recipient_and_scope_locked_during_delivery(self):
        """Concurrent changes must wait until mail delivery finishes."""
        def check_locks():
            try:
                with transaction.atomic():
                    for row in (self.owner, self.token, self.org):
                        self.assertFalse(type(row).objects.select_for_update(skip_locked=True).filter(pk=row.pk).exists())
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            def deliver(*args, **kwargs):
                pool.submit(check_locks).result(timeout=10)
                return mail.send_mail(*args, **kwargs)

            with patch('tokens.management.commands.remind_token_expiry.send_mail', side_effect=deliver):
                self.assertTrue(notify(self.token.pk, 7))
        self.assertEqual(len(mail.outbox), 1)

    @skipUnlessDBFeature('has_select_for_update')
    def test_concurrent_dispatch(self):
        """Two overlapping workers should record and deliver one reminder."""
        barrier = Barrier(2, timeout=10)

        def dispatch():
            try:
                barrier.wait()
                return notify(self.token.pk, 7)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            workers = [pool.submit(dispatch) for _ in range(2)]
            self.assertCountEqual([worker.result(timeout=10) for worker in workers], [True, False])
        self.assertEqual(len(mail.outbox), 1)
