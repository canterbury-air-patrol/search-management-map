"""
Tests for API token generation and lookup.
"""

import hashlib
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import RequestFactory, TestCase
from django.utils import timezone

from assets.models import Asset, AssetType
from mission.models import Mission
from organization.models import Organization

from .models import (
    APIToken,
    SCOPE_ALL_ASSETS,
    SCOPE_ALL_MISSIONS,
    SCOPE_ASSET,
    SCOPE_GLOBAL,
    SCOPE_MISSION,
    SCOPE_ORGANIZATION,
    TOKEN_MARKER,
)


class APITokenTestCase(TestCase):
    """
    Tests for APIToken model helpers.
    """
    def setUp(self):
        self.user = get_user_model().objects.create_user('token-user')

    def create_token(self, **kwargs):
        """
        Create a persisted token and return its raw value with the model row.
        """
        raw, prefix, key = APIToken.generate()
        kwargs.setdefault('scope_type', SCOPE_GLOBAL)
        token = APIToken.objects.create(
            key=key,
            prefix=prefix,
            name='test token',
            owner=self.user,
            **kwargs,
        )
        return raw, token

    def test_generate_returns_raw_prefix_and_hash(self):
        """
        Token generation returns the raw secret separately from the digest.
        """
        raw, prefix, key = APIToken.generate()

        self.assertTrue(raw.startswith(TOKEN_MARKER))
        self.assertEqual(len(raw), len(TOKEN_MARKER) + 64)
        self.assertEqual(prefix, raw[:len(TOKEN_MARKER) + 8])
        self.assertEqual(key, hashlib.sha256(raw.encode()).hexdigest())
        self.assertNotEqual(raw, key)

    def test_lookup_returns_active_token(self):
        """
        An active token can be looked up from its raw secret.
        """
        raw, token = self.create_token()

        self.assertEqual(APIToken.lookup(raw), token)

    def test_lookup_rejects_unknown_token(self):
        """
        Unknown raw secrets do not match any token.
        """
        self.create_token()

        self.assertIsNone(APIToken.lookup(TOKEN_MARKER + '0' * 64))

    def test_lookup_rejects_missing_token(self):
        """
        A missing or empty secret is invalid rather than an error.
        """
        self.assertIsNone(APIToken.lookup(None))
        self.assertIsNone(APIToken.lookup(''))

    def test_lookup_rejects_token_without_marker(self):
        """
        A secret without the token marker is refused, even if its digest matches.
        """
        raw, token = self.create_token()
        unmarked = raw[len(TOKEN_MARKER):]
        token.key = hashlib.sha256(unmarked.encode()).hexdigest()
        token.save(update_fields=['key'])

        self.assertIsNone(APIToken.lookup(unmarked))

    def test_lookup_rejects_revoked_token(self):
        """
        Revoked tokens are treated as invalid.
        """
        raw, _token = self.create_token(revoked=True)

        self.assertIsNone(APIToken.lookup(raw))

    def test_lookup_rejects_expired_token(self):
        """
        Expired tokens are treated as invalid.
        """
        raw, _token = self.create_token(expires=timezone.now() - timedelta(seconds=1))

        self.assertIsNone(APIToken.lookup(raw))

    def test_lookup_rejects_token_at_expiry(self):
        """
        A token is already invalid at its exact expiry time.
        """
        expires = timezone.now() + timedelta(hours=1)
        raw, _token = self.create_token(expires=expires)

        with patch('tokens.models.timezone.now', return_value=expires):
            self.assertIsNone(APIToken.lookup(raw))

    def test_lookup_accepts_unexpired_token(self):
        """
        Tokens with a future expiry are still valid.
        """
        raw, token = self.create_token(expires=timezone.now() + timedelta(hours=1))

        self.assertEqual(APIToken.lookup(raw), token)


class APITokenConstraintTestCase(TestCase):
    """
    Tests for the database constraints on APIToken.
    """
    def setUp(self):
        self.user = get_user_model().objects.create_user('constraint-user')
        self.organization = Organization.objects.create(name='Org', creator=self.user)
        self.mission = Mission.objects.create(mission_name='Mission', creator=self.user)
        asset_type = AssetType.objects.create(name='type', description='type')
        self.asset = Asset.objects.create(name='asset', asset_type=asset_type, owner=self.user)

    def create_token(self, **kwargs):
        """
        Persist a token with the given fields.
        """
        _raw, prefix, key = APIToken.generate()
        return APIToken.objects.create(key=key, prefix=prefix, name='token', owner=self.user, **kwargs)

    def assert_rejected(self, **kwargs):
        """
        Assert the database refuses a token with the given fields.
        """
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.create_token(**kwargs)

    def test_scope_type_is_required(self):
        """
        A token without a scope is refused rather than defaulting to global.
        """
        self.assert_rejected()

    def test_narrow_scopes_require_their_resource(self):
        """
        Organization, mission and asset scopes need the matching resource.
        """
        self.assert_rejected(scope_type=SCOPE_ORGANIZATION)
        self.assert_rejected(scope_type=SCOPE_MISSION)
        self.assert_rejected(scope_type=SCOPE_ASSET)

    def test_scopes_refuse_unrelated_resources(self):
        """
        Resources that the scope does not use are refused.
        """
        self.assert_rejected(scope_type=SCOPE_GLOBAL, asset=self.asset)
        self.assert_rejected(scope_type=SCOPE_MISSION, mission=self.mission, organization=self.organization)
        self.assert_rejected(scope_type=SCOPE_ASSET, asset=self.asset, mission=self.mission)
        self.assert_rejected(scope_type=SCOPE_ALL_MISSIONS, mission=self.mission)

    def test_valid_scopes_are_accepted(self):
        """
        Each scope accepts its own resource, and the collection scopes accept
        an organization restriction.
        """
        self.create_token(scope_type=SCOPE_GLOBAL)
        self.create_token(scope_type=SCOPE_ORGANIZATION, organization=self.organization)
        self.create_token(scope_type=SCOPE_MISSION, mission=self.mission)
        self.create_token(scope_type=SCOPE_ASSET, asset=self.asset)
        self.create_token(scope_type=SCOPE_ALL_MISSIONS)
        self.create_token(scope_type=SCOPE_ALL_MISSIONS, organization=self.organization)
        self.create_token(scope_type=SCOPE_ALL_ASSETS, organization=self.organization)

    def test_admin_requires_write(self):
        """
        Admin permission without write permission is refused.
        """
        self.assert_rejected(scope_type=SCOPE_GLOBAL, can_write=False, can_admin=True)
        self.create_token(scope_type=SCOPE_GLOBAL, can_write=True, can_admin=True)


class APITokenAdminTestCase(TestCase):
    """
    Tests for the APIToken admin registration.
    """
    def setUp(self):
        self.model_admin = site.get_model_admin(APIToken)
        self.superuser = get_user_model().objects.create_superuser('admin', 'admin@example.org', 'pw')
        self.request = RequestFactory().get('/admin/')
        self.request.user = self.superuser
        _raw, prefix, key = APIToken.generate()
        self.token = APIToken.objects.create(
            key=key,
            prefix=prefix,
            name='admin token',
            owner=self.superuser,
            scope_type=SCOPE_MISSION,
            mission=Mission.objects.create(mission_name='Mission', creator=self.superuser),
        )

    def test_admin_cannot_add_tokens(self):
        """
        The admin cannot mint tokens, since it cannot show the secret.
        """
        self.assertFalse(self.model_admin.has_add_permission(self.request))

    def test_admin_can_only_edit_name(self):
        """
        Secrets, scope, permissions and revocation are read-only in the form.
        """
        readonly = self.model_admin.get_readonly_fields(self.request, self.token)

        self.assertNotIn('name', readonly)
        for field_name in ('key', 'prefix', 'owner', 'scope_type', 'organization', 'mission', 'asset',
                           'can_read', 'can_write', 'can_admin', 'expires', 'revoked'):
            self.assertIn(field_name, readonly)

    def test_revoke_action_revokes_selected_tokens(self):
        """
        The revoke action revokes the selected tokens.
        """
        self.client.force_login(self.superuser)

        response = self.client.post('/admin/tokens/apitoken/', {
            'action': 'revoke_tokens',
            '_selected_action': [self.token.pk],
        })

        self.assertEqual(response.status_code, 302)
        self.token.refresh_from_db()
        self.assertTrue(self.token.revoked)

    def test_stale_form_does_not_reactivate_revoked_token(self):
        """
        Saving a form loaded before a revocation keeps the token revoked.
        """
        stale = APIToken.objects.get(pk=self.token.pk)
        APIToken.objects.filter(pk=self.token.pk).update(revoked=True)
        stale.name = 'renamed'

        self.model_admin.save_model(self.request, stale, SimpleNamespace(changed_data=['name']), change=True)

        self.token.refresh_from_db()
        self.assertEqual(self.token.name, 'renamed')
        self.assertTrue(self.token.revoked)
