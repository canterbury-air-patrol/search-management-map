"""Retry guarantees for session-authenticated credential creation."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature

from smm.tests import SMMTestUsers

from . import views
from .models import APIToken, TokenCreation, TokenEvent


DATA = {'name': 'tracker', 'scope_type': 'global'}
KEY = {'HTTP_IDEMPOTENCY_KEY': 'tracker-1'}


class TokenRetryTests(TestCase):
    """A retry identifies one credential without replaying the secret."""

    def setUp(self):
        self.smm = SMMTestUsers()
        self.post = self.smm.client1.post

    def test_matching_retry(self):
        """A fresh CSRF value and different field order leave the result unchanged."""
        first = self.post('/tokens/', DATA, **KEY)
        self.assertEqual(first.status_code, 201)
        self.assertIn("no-store", first["Cache-Control"])
        expected = first.json()
        raw = expected.pop('token')
        self.assertEqual(APIToken.lookup(raw).pk, expected['id'])
        reordered = dict(reversed(DATA.items()), csrfmiddlewaretoken='fresh')
        with patch.object(APIToken, 'generate') as generate:
            retry = self.post('/tokens/', reordered, **KEY)
            generate.assert_not_called()
        self.assertEqual(retry.status_code, 200)
        self.assertIn('no-store', retry['Cache-Control'])
        self.assertEqual(retry.json(), expected)
        self.assertEqual(TokenEvent.objects.filter(action="created").count(), 1)
        self.assertEqual(APIToken.objects.count(), 1)

    @override_settings(TOKEN_MAX_DAYS=None)
    def test_equivalent_expiry_offsets(self):
        """Only a change in the expiry instant should cause a conflict."""
        first = self.post('/tokens/', dict(DATA, expires='2099-01-01T12:00:00+13:00'), **KEY)
        self.assertEqual(first.status_code, 201)
        retry = self.post('/tokens/', dict(DATA, expires='2098-12-31T23:00:00Z'), **KEY)
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json()['id'], first.json()['id'])
        self.assertNotIn('token', retry.json())
        changed = self.post('/tokens/', dict(DATA, expires='2098-12-31T23:00:01Z'), **KEY)
        self.assertEqual(changed.status_code, 409)
        self.assertEqual(APIToken.objects.count(), 1)

    def test_changed_permissions_conflict(self):
        """A key cannot be repurposed for another valid payload."""
        self.post('/tokens/', DATA, **KEY)
        response = self.post('/tokens/', dict(DATA, can_write='true'), **KEY)
        self.assertEqual(response.status_code, 409)
        self.assertFalse(APIToken.objects.get().can_write)

    def test_revoked_and_deleted_tokens(self):
        """A delayed retry cannot replace or reactivate a retired credential."""
        first = self.post('/tokens/', DATA, **KEY).json()
        self.post(f"/tokens/{first['id']}/revoke/")
        retry = self.post('/tokens/', DATA, **KEY)
        self.assertTrue(retry.json()['revoked'])
        self.assertNotIn('token', retry.json())
        APIToken.objects.get().delete()
        self.assertEqual(self.post('/tokens/', DATA, **KEY).status_code, 410)
        self.assertFalse(APIToken.objects.exists())

    def test_independent_requests(self):
        """Other users, new keys and unkeyed requests each issue fresh credentials."""
        for client in (self.smm.client1, self.smm.client2):
            response = client.post('/tokens/', DATA, **KEY)
            self.assertEqual(response.status_code, 201)
        for headers in ({'HTTP_IDEMPOTENCY_KEY': 'next'}, {}, {}):
            self.assertEqual(self.post('/tokens/', DATA, **headers).status_code, 201)
        self.assertEqual(APIToken.objects.count(), 5)
        self.assertEqual(TokenCreation.objects.count(), 3)

    def test_invalid_requests(self):
        """Invalid input must leave the key available for correction."""
        for key in ('', '   ', 'x' * 256):
            response = self.post('/tokens/', DATA, HTTP_IDEMPOTENCY_KEY=key)
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.post('/tokens/', {}, **KEY).status_code, 400)
        self.assertFalse(TokenCreation.objects.exists())
        self.assertFalse(TokenEvent.objects.exists())
        self.assertFalse(APIToken.objects.exists())

    def test_failed_response_releases_key(self):
        """A failure after insertion rolls back both database rows."""
        with patch('tokens.views._token_summary', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.post('/tokens/', DATA, **KEY)
        self.assertFalse(TokenCreation.objects.exists())
        self.assertFalse(TokenEvent.objects.exists())
        self.assertFalse(APIToken.objects.exists())
        self.assertEqual(self.post('/tokens/', DATA, **KEY).status_code, 201)


class ConcurrentTokenRetryTests(TransactionTestCase):
    """Exercise the uniqueness constraint across independent transactions."""

    def _submit_pair(self, left, right):
        cookies = SMMTestUsers().client1.cookies
        barrier = Barrier(2, timeout=10)

        def submit(data):
            try:
                client = Client()
                client.cookies = cookies.copy()
                barrier.wait()
                return client.post('/tokens/', data, **KEY)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(submit, (left, right)))

    def test_concurrent_retry(self):
        """Only one of two competing requests receives the raw secret."""
        retry, first = sorted(self._submit_pair(DATA, DATA), key=lambda r: r.status_code)
        self.assertEqual((retry.status_code, first.status_code), (200, 201))
        expected = first.json()
        self.assertEqual(APIToken.lookup(expected.pop('token')), APIToken.objects.get())
        self.assertEqual(retry.json(), expected)
        self.assertEqual(TokenEvent.objects.filter(action="created").count(), 1)

    def test_concurrent_conflict(self):
        """Only the winning request determines the credential's permissions."""
        read, write = self._submit_pair(DATA, dict(DATA, can_write='true'))
        self.assertCountEqual([read.status_code, write.status_code], [201, 409])
        first, conflict = (read, write) if read.status_code == 201 else (write, read)
        self.assertNotIn('token', conflict.json())
        token = APIToken.objects.get()
        self.assertEqual(APIToken.lookup(first.json()['token']), token)
        self.assertEqual(token.can_write, write.status_code == 201)


class BulkRevocationTests(TestCase):
    """Mass revocation must leave other owners and browser sessions untouched."""

    def test_confirmation_and_retry(self):
        """A lost issuance response cannot undo an account-wide revocation."""
        users = SMMTestUsers()
        client = Client(enforce_csrf_checks=True)
        client.force_login(users.user1)
        client.get('/')
        csrf = {'HTTP_X_CSRFTOKEN': client.cookies['csrftoken'].value}
        url = '/tokens/revoke-all/'
        first = client.post('/tokens/', DATA, **KEY, **csrf).json()
        client.post('/tokens/', DATA, **csrf)
        old = client.post('/tokens/', DATA, **csrf).json()
        client.post(f"/tokens/{old['id']}/revoke/", **csrf)
        other = users.client2.post('/tokens/', DATA).json()
        self.assertIn("devices and feeds", client.get(url).json()["warning"])
        self.assertEqual(client.get(url).json()['count'], 2)
        self.assertEqual(client.post(url, {'confirm': 'yes'}).status_code, 403)
        self.assertEqual(client.post(url, {'confirm': 'no'}, **csrf).status_code, 400)
        self.assertEqual(client.get(url).json()['count'], 2)
        for count in (2, 0):
            self.assertEqual(client.post(url, {'confirm': 'yes'}, **csrf).json(), {'revoked': count})
        self.assertIsNone(APIToken.lookup(first['token']))
        self.assertIsNotNone(APIToken.lookup(other['token']))
        retry = client.post('/tokens/', DATA, **KEY, **csrf).json()
        self.assertEqual(retry['id'], first['id'])
        self.assertTrue(retry['revoked'])
        self.assertNotIn('token', retry)
        self.assertEqual(len(client.get('/tokens/').json()['tokens']), 3)
        self.assertEqual(TokenEvent.objects.filter(action="revoked", actor_id=users.user1.pk).count(), 3)


class ConcurrentBulkRevocationTests(TransactionTestCase):
    """Account-wide revocation must include credentials still being issued."""

    def _revoke_during(self, step, issuer, url, data, **headers):
        """Revoke everything when an issuing request reaches the given step."""
        revoker = Client()
        revoker.cookies = issuer.cookies.copy()
        proceed = getattr(*step)
        revocations = []

        def revoke_all():
            try:
                return revoker.post('/tokens/revoke-all/', {'confirm': 'yes'})
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            def proceed_during_revocation(*args):
                # Issuance is mid-transaction. Without the owner lock,
                # revocation can finish here and miss the new token.
                revocations.append(pool.submit(revoke_all))
                wait(revocations, timeout=1)
                return proceed(*args)

            with patch.object(*step, side_effect=proceed_during_revocation):
                issued = issuer.post(url, data, **headers)
            revoked = revocations[0].result(timeout=10)

        self.assertEqual(issued.status_code, 201)
        self.assertIsNone(APIToken.lookup(issued.json()['token']))
        return revoked.json()

    @skipUnlessDBFeature('has_select_for_update')
    def test_revocation_waits_for_issuance(self):
        """A token committed during revocation must not outlive it."""
        issuer = SMMTestUsers().client1
        self.assertEqual(self._revoke_during((APIToken, 'generate'), issuer, '/tokens/', DATA), {'revoked': 1})

    @skipUnlessDBFeature('has_select_for_update')
    def test_revocation_waits_for_rotation(self):
        """Rotation must lock the owner before the source to avoid a deadlock."""
        issuer = SMMTestUsers().client1
        source = issuer.post('/tokens/', DATA).json()
        revoked = self._revoke_during((views, '_create_token'), issuer, f"/tokens/{source['id']}/rotate/",
                                      {'confirm': 'yes', 'expires': ''}, **KEY)
        self.assertEqual(revoked, {'revoked': 2})
        self.assertIsNone(APIToken.lookup(source['token']))


class DescriptionTests(TestCase):
    """Enforce operational description bounds and preserve old retry hashes."""

    def test_description(self):
        """Normalize before comparing and return literal Unicode as metadata."""
        client = SMMTestUsers().client1
        for invalid in ('x' * 501, 'device\x00'):
            self.assertEqual(client.post('/tokens/', dict(DATA, description=invalid), **KEY).status_code, 400)
        text = 'Ōtautahi <boat> ' + '船' * 484
        self.assertEqual(len(text), 500)
        result = client.post('/tokens/', dict(DATA, description=' ' + text + ' '), **KEY)
        self.assertEqual(result.json()['description'], text)
        self.assertEqual(client.get('/tokens/').json()['tokens'][0]['description'], text)
        self.assertEqual(client.post('/tokens/', dict(DATA, description=text), **KEY).status_code, 200)
        self.assertEqual(client.post('/tokens/', DATA, **KEY).status_code, 409)
        self.assertEqual(APIToken.objects.count(), 1)

    def test_blank_and_omitted(self):
        """A blank value remains equivalent to not submitting a description."""
        post = SMMTestUsers().client1.post
        self.assertEqual(post('/tokens/', DATA, **KEY).json()['description'], '')
        self.assertEqual(post('/tokens/', dict(DATA, description='  '), **KEY).status_code, 200)
        legacy = {**DATA, 'asset_id': None, 'mission_id': None, 'organization_id': None, 'expires': None,
                  'can_read': True, 'can_write': False, 'can_admin': False}
        digest = hashlib.sha256(json.dumps(legacy, sort_keys=True).encode()).hexdigest()
        self.assertEqual(TokenCreation.objects.get().request_hash, digest)
