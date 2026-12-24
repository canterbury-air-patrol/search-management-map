"""Lifecycle history and staff access."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, connections, transaction
from django.test import TestCase, TransactionTestCase, override_settings, skipUnlessDBFeature

from assets.models import Asset, AssetType
from smm.tests import SMMTestUsers

from .lifecycle import revoke
from .models import APIToken, TokenEvent
from .test_helpers import create_api_token


class TokenEventTests(TestCase):
    """Historical identifiers are independent of live token records."""

    def setUp(self):
        self.users = SMMTestUsers()
        self.owner = self.users.user1
        self.staff = self.users.user2
        self.staff.is_staff = True
        self.staff.save()
        self.raw, self.token = create_api_token(self.owner)

    @override_settings(TOKEN_DEFAULT_DAYS=None, TOKEN_MAX_DAYS=None)
    def test_issue_metadata(self):
        """Only allow selected metadata to survive credential cleanup."""
        self.users.client1.post("/tokens/", {"name": "device", "scope_type": "global"})
        self.assertEqual(TokenEvent.objects.get().details, {
            "scope": "global", "name": "device", "expires": None, "read": True, "write": False, "admin": False,
            "mission_id": None, "organization_id": None, "asset_id": None,
        })

    def test_staff_access(self):
        """Only staff with view access may inspect history."""
        url = '/admin/tokens/tokenevent/'
        client = self.users.client2
        revoke(APIToken.objects.all(), self.staff)
        event = TokenEvent.objects.get()
        self.assertEqual((event.actor_id, event.owner_id), (self.staff.pk, self.owner.pk))
        self.staff.user_permissions.add(Permission.objects.get(codename='change_tokenevent'))
        self.assertEqual(client.get(url).status_code, 403)
        self.staff.user_permissions.add(Permission.objects.get(codename='view_tokenevent'))
        self.assertContains(client.get(url), 'revoked')
        self.assertEqual(client.post(f'{url}{event.pk}/delete/', {'post': 'yes'}).status_code, 403)

    def test_admin_changes(self):
        """Rename and delete keep attribution without copying credential material."""
        self.staff.is_superuser = True
        self.staff.save()
        url = f'/admin/tokens/apitoken/{self.token.pk}/'
        client = self.users.client2
        self.assertEqual(client.post(url + 'change/', {'name': 'tracker'}).status_code, 302)
        self.assertEqual(client.post(url + 'delete/', {'post': 'yes'}).status_code, 302)
        events = TokenEvent.objects.filter(token_id=self.token.pk, actor_id=self.staff.pk).order_by('pk')
        self.assertEqual(list(events.values_list('action', flat=True)), ['renamed', 'deleted'])
        self.assertEqual(events.first().details, {'previous': self.token.name, 'name': 'tracker'})
        self.assertFalse(admin.site.get_model_admin(TokenEvent).has_add_permission(None))

    def test_owner_deletion(self):
        """Deleting an account through admin must retain the deleting staff ID."""
        self.staff.is_superuser = True
        self.staff.save()
        response = self.users.client2.post(f'/admin/auth/user/{self.owner.pk}/delete/', {'post': 'yes'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(APIToken.objects.exists())
        event = TokenEvent.objects.get()
        self.assertEqual((event.action, event.token_id, event.owner_id, event.actor_id),
                         ('deleted', self.token.pk, self.owner.pk, self.staff.pk))

    def test_bulk_asset_deletion(self):
        """Audit each cascaded token once and leave unrelated credentials alone."""
        self.staff.is_superuser = True
        self.staff.save()
        asset = Asset.objects.create(name='boat', asset_type=AssetType.objects.create(name='vessel'))
        tokens = [create_api_token(self.owner, scope_type='asset', asset=asset)[1] for _ in range(2)]
        response = self.users.client2.post('/admin/assets/asset/', {
            'action': 'delete_selected', '_selected_action': [asset.pk], 'post': 'yes',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(APIToken.objects.get(), self.token)
        events = TokenEvent.objects.filter(action='deleted', actor_id=self.staff.pk, owner_id=self.owner.pk)
        self.assertCountEqual(events.values_list('token_id', flat=True), [token.pk for token in tokens])

    def test_cleanup_after_admin_request(self):
        """A later background deletion must not inherit the previous admin actor."""
        self.staff.is_superuser = True
        self.staff.save()
        self.users.client2.post(f'/admin/tokens/apitoken/{self.token.pk}/change/', {'name': 'device'})
        self.token.delete()
        self.assertEqual(list(TokenEvent.objects.values_list('action', flat=True)), ['renamed'])

    def test_cascade_rollback(self):
        """Failure to audit a cascade must also preserve the parent account."""
        self.staff.is_superuser = True
        self.staff.save()
        with patch.object(TokenEvent, 'record', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.users.client2.post(f'/admin/auth/user/{self.owner.pk}/delete/', {'post': 'yes'})
        self.assertIsNotNone(APIToken.lookup(self.raw))

    def test_revocation_rollback(self):
        """An unavailable audit store must abort the revocation as well."""
        with patch.object(TokenEvent.objects, 'bulk_create', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            revoke(APIToken.objects.all(), self.staff)
        self.assertIsNotNone(APIToken.lookup(self.raw))
        self.assertFalse(TokenEvent.objects.exists())


class AdminTokenLockTests(TransactionTestCase):
    """An admin action must never wait for the owner while holding token locks."""

    @skipUnlessDBFeature('has_select_for_no_key_update')
    def test_admin_actions_leave_owner_unlocked(self):
        """Hold the same owner lock as revoke-all and exercise the real changelist joins."""
        users = SMMTestUsers()
        users.user2.is_staff = users.user2.is_superuser = True
        users.user2.save()
        _, token = create_api_token(users.user1)

        def run_actions():
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '1s'")
                    for action in ('revoke_tokens', 'delete_selected'):
                        response = users.client2.post('/admin/tokens/apitoken/', {
                            'action': action, '_selected_action': [token.pk], 'post': 'yes',
                        })
                        self.assertEqual(response.status_code, 302)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
            get_user_model().objects.select_for_update(no_key=True).get(pk=users.user1.pk)
            pool.submit(run_actions).result(timeout=10)
        self.assertFalse(APIToken.objects.exists())
        events = TokenEvent.objects.filter(token_id=token.pk, actor_id=users.user2.pk).order_by('pk')
        self.assertEqual(list(events.values_list('action', flat=True)), ['revoked', 'deleted'])
