"""
Tests for token management views.
"""

from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.test import Client, TestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from assets.tests import AssetsHelpers
from mission.tests import MissionFunctions
from organization.models import Organization
from smm.tests import SMMTestUsers

from .models import APIToken, SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS, SCOPE_ASSET, SCOPE_GLOBAL, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token


class TokenManagementViewTestCase(TestCase):
    """
    Tests for listing, creating, and revoking API tokens.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.missions = MissionFunctions(self.smm)
        self.mission = self.missions.create_mission('token management mission')
        self.client = Client()

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def test_list_returns_only_own_tokens_without_raw_secret(self):
        """
        Token list includes only the session user's token metadata.
        """
        raw, token = create_api_token(self.smm.user1)
        _other_raw, other_token = create_api_token(self.smm.user2)
        last_used = timezone.now() - timedelta(minutes=1)
        token.name = 'own token'
        token.last_used = last_used
        token.save(update_fields=['name', 'last_used'])
        other_token.name = 'other token'
        other_token.save(update_fields=['name'])

        response = self.smm.client1.get('/tokens/')

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual([item['id'] for item in data['tokens']], [token.pk])
        self.assertEqual(data['tokens'][0]['name'], 'own token')
        self.assertEqual(data['tokens'][0]['prefix'], token.prefix)
        self.assertEqual(data['tokens'][0]['last_used'], last_used.isoformat())
        self.assertNotIn('token', data['tokens'][0])
        self.assertNotEqual(data['tokens'][0]['prefix'], raw)
        self.assertNotIn(other_token.pk, [item['id'] for item in data['tokens']])

    def test_create_token_returns_raw_secret_once(self):
        """
        Token creation returns the raw secret, but later lists only metadata.
        """
        response = self.smm.client1.post('/tokens/', data={
            'name': 'created token',
            'scope_type': SCOPE_GLOBAL,
            'can_read': 'true',
            'can_write': 'true',
        })

        self.assertEqual(response.status_code, 201)
        data = response.json()
        raw = data['token']
        token = APIToken.objects.get(pk=data['id'])
        self.assertEqual(token.name, 'created token')
        self.assertTrue(token.can_read)
        self.assertTrue(token.can_write)
        self.assertIsNone(data['last_used'])
        self.assertEqual(APIToken.lookup(raw), token)

        list_response = self.smm.client1.get('/tokens/')
        self.assertNotIn('token', list_response.json()['tokens'][0])

    def test_create_token_requires_scope_type(self):
        """
        Token creation without a scope_type is refused instead of defaulting to global.
        """
        with patch.object(APIToken, 'generate') as generate:
            response = self.smm.client1.post('/tokens/', data={'name': 'no scope'})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['error'], 'scope_type is required')
        generate.assert_not_called()
        self.assertFalse(APIToken.objects.filter(name='no scope').exists())

    def test_create_token_with_mission_scope(self):
        """
        Token creation can persist a mission scope.
        """
        response = self.smm.client1.post('/tokens/', data={
            'name': 'mission token',
            'scope_type': SCOPE_MISSION,
            'mission_id': self.mission.mission_pk,
        })

        self.assertEqual(response.status_code, 201)
        token = APIToken.objects.get(pk=response.json()['id'])
        self.assertEqual(token.scope_type, SCOPE_MISSION)
        self.assertEqual(token.mission_id, int(self.mission.mission_pk))

    def test_invalid_creation_fields(self):
        """Reject invalid inputs before generating a credential or writing a row."""
        organization = Organization.objects.create(name='org', creator=self.smm.user1)
        asset = AssetsHelpers(self.smm).create_asset()
        mission_id = self.mission.mission_pk
        cases = (
            ({'name': '   '}, 'name must be between 1 and 255 characters'),
            ({'name': 'x' * 256}, 'name must be between 1 and 255 characters'),
            ({'scope_type': 'unknown'}, 'scope_type is not valid'),
            ({'scope_type': SCOPE_ORGANIZATION}, 'organization_id is required for org scope'),
            ({'scope_type': SCOPE_ASSET}, 'asset_id is required for asset scope'),
            ({'scope_type': SCOPE_MISSION}, 'mission_id is required for mission scope'),
            ({'scope_type': SCOPE_MISSION, 'mission_id': 'abc'}, 'mission_id must be a valid id'),
            ({'scope_type': SCOPE_MISSION, 'mission_id': '999999'}, 'mission_id does not exist'),
            ({'scope_type': SCOPE_MISSION, 'mission_id': '9' * 25}, 'mission_id must be a valid id'),
            ({'scope_type': SCOPE_MISSION, 'mission_id': '9' * 5000}, 'mission_id must be a valid id'),
            ({'mission_id': mission_id}, 'mission_id is not valid for global scope'),
            (
                {'scope_type': SCOPE_MISSION, 'mission_id': mission_id, 'organization_id': organization.pk},
                'organization_id is not valid for mission scope',
            ),
            (
                {'scope_type': SCOPE_ASSET, 'asset_id': asset.pk, 'mission_id': mission_id},
                'mission_id is not valid for asset scope',
            ),
            ({'can_admin': 'true'}, 'can_admin requires can_write'),
            ({'can_admin': 'true', 'can_write': 'false'}, 'can_admin requires can_write'),
            ({'can_read': 'maybe'}, 'can_read must be a boolean'),
            ({'can_write': 'invalid'}, 'can_write must be a boolean'),
            ({'can_admin': 'invalid', 'can_write': 'true'}, 'can_admin must be a boolean'),
            ({'expires': 'invalid'}, 'expires must be an ISO 8601 datetime'),
            ({'expires': '2099-02-30T12:00:00Z'}, 'expires must be an ISO 8601 datetime'),
            ({'expires': (timezone.now() - timedelta(minutes=1)).isoformat()}, 'expires must be in the future'),
        )
        count = APIToken.objects.count()
        for fields, expected_error in cases:
            with self.subTest(fields=fields), patch.object(APIToken, 'generate') as generate:
                data = {'name': 'test token', 'scope_type': SCOPE_GLOBAL, **fields}
                response = self.smm.client1.post('/tokens/', data=data)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()['error'], expected_error)
                generate.assert_not_called()
                self.assertEqual(APIToken.objects.count(), count)

    def test_expiring_mission_token(self):
        """A trimmed maximum-length name is valid and expiry ends authentication."""
        expires = timezone.now() + timedelta(hours=1)
        name = 'x' * 255
        response = self.smm.client1.post('/tokens/', data={
            'name': f' {name} ',
            'scope_type': SCOPE_MISSION,
            'mission_id': self.mission.mission_pk,
            'expires': expires.isoformat(),
        })

        self.assertEqual(response.status_code, 201)
        data = response.json()
        token = APIToken.lookup(data['token'])
        self.assertEqual(token.name, name)
        self.assertEqual(token.expires, expires)
        self.assertEqual(data['expires'], expires.isoformat())
        with patch('tokens.models.timezone.now', return_value=expires):
            self.assertIsNone(APIToken.lookup(data['token']))

    def test_explicit_permissions(self):
        """Preserve explicit false values and supported HTML boolean spellings."""
        response = self.smm.client1.post('/tokens/', data={
            'name': 'admin', 'scope_type': SCOPE_GLOBAL,
            'can_read': 'OFF', 'can_write': 'yes', 'can_admin': '1',
        })
        self.assertEqual(response.status_code, 201)
        token = APIToken.lookup(response.json()['token'])
        self.assertFalse(token.can_read)
        self.assertTrue(token.can_write)
        self.assertTrue(token.can_admin)

    def test_deleted_organization(self):
        """Soft deletion blocks both issuance and lookup for all qualified scopes."""
        organization = Organization.objects.create(name='org', creator=self.smm.user1)
        credentials = []
        for scope in (SCOPE_ORGANIZATION, SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS):
            data = {'name': scope, 'scope_type': scope, 'organization_id': organization.pk}
            response = self.smm.client1.post('/tokens/', data=data)
            self.assertEqual(response.status_code, 201)
            raw = response.json()['token']
            self.assertIsNotNone(APIToken.lookup(raw))
            credentials.append((data, raw))

        organization.deleted = timezone.now()
        organization.save(update_fields=['deleted'])
        for data, raw in credentials:
            with self.subTest(scope=data['scope_type']):
                self.assertIsNone(APIToken.lookup(raw))
                self.assertEqual(self.smm.client1.post('/tokens/', data=data).status_code, 400)

    @skipUnlessDBFeature('has_select_for_update')
    def test_creation_locks_resource_before_insert(self):
        """A concurrent delete must wait until token creation commits."""
        with CaptureQueriesContext(connection) as queries:
            response = self.smm.client1.post('/tokens/', data={
                'name': 'locked', 'scope_type': SCOPE_MISSION, 'mission_id': self.mission.mission_pk,
            })
        self.assertEqual(response.status_code, 201)
        statements = [query['sql'] for query in queries]
        lock = next(i for i, sql in enumerate(statements) if 'mission_mission' in sql and 'FOR UPDATE' in sql)
        insert = next(i for i, sql in enumerate(statements) if 'INSERT INTO "tokens_apitoken"' in sql)
        self.assertLess(lock, insert)

    def test_oversized_revocation_ids(self):
        """Out-of-range and unparseable IDs behave like missing tokens."""
        for length in (25, 5000):
            with self.subTest(length=length):
                response = self.smm.client1.post('/tokens/' + '9' * length + '/revoke/')
                self.assertEqual(response.status_code, 403)

    def test_revoke_token(self):
        """
        Revoking a token prevents future lookup with its raw secret.
        """
        raw, token = create_api_token(self.smm.user1)

        response = self.smm.client1.post(f'/tokens/{token.pk}/revoke/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'revoked')
        token.refresh_from_db()
        self.assertTrue(token.revoked)
        self.assertIsNone(APIToken.lookup(raw))

    def test_cannot_revoke_another_users_token(self):
        """
        Users cannot revoke tokens owned by someone else.
        """
        _raw, token = create_api_token(self.smm.user2)

        response = self.smm.client1.post(f'/tokens/{token.pk}/revoke/')

        self.assertEqual(response.status_code, 403)
        token.refresh_from_db()
        self.assertFalse(token.revoked)

    def test_unauthenticated_access_redirects(self):
        """
        Token management requires a login session.
        """
        response = self.smm.unauth_client.get('/tokens/')

        self.assertEqual(response.status_code, 302)
        self.assertIn('/accounts/login/', response['Location'])

    def test_api_token_cannot_manage_tokens(self):
        """
        API-token-authenticated requests cannot list, create, or revoke tokens.
        """
        raw, token = create_api_token(self.smm.user1, can_write=True)

        list_response = self.client.get('/tokens/', **self.bearer(raw))
        create_response = self.client.post('/tokens/', data={'name': 'blocked'}, **self.bearer(raw))
        revoke_response = self.client.post(f'/tokens/{token.pk}/revoke/', **self.bearer(raw))

        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(create_response.status_code, 403)
        self.assertEqual(revoke_response.status_code, 403)
        token.refresh_from_db()
        self.assertFalse(token.revoked)


class SettingsPageTests(TestCase):
    """Only the signed-in owner can use the account screen."""

    def test_settings(self):
        """Render a CSRF-enabled page without exposing existing credentials."""
        users = SMMTestUsers()
        raw, token = create_api_token(users.user1)
        url = '/tokens/settings/'
        self.assertEqual(self.client.get(url).status_code, 302)
        self.assertEqual(self.client.get(url, HTTP_X_API_KEY=raw).status_code, 403)
        response = users.client1.get(url)
        self.assertContains(response, '/static/user/settings.js')
        self.assertIn('csrftoken', response.cookies)
        self.assertNotContains(response, token.key)
        self.assertIn('no-store', response['Cache-Control'])


class TokenInfoTests(TestCase):
    """The discovery exception cannot be used for general reads."""

    def test_organization_restricted_grants(self):
        """Collection grants retain their organization, admin flag and expiry."""
        owner = SMMTestUsers().user1
        organization = Organization.objects.create(name='org', creator=owner)
        expires = timezone.now() + timedelta(days=1)
        for scope in (SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS):
            with self.subTest(scope=scope):
                raw, _ = create_api_token(owner, scope_type=scope, organization=organization,
                                          can_write=True, can_admin=True, expires=expires)
                response = self.client.get('/tokens/current/', HTTP_X_API_KEY=raw)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {
                    'scope_type': scope, 'organization_id': organization.pk, 'mission_id': None, 'asset_id': None,
                    'can_read': True, 'can_write': True, 'can_admin': True, 'expires': expires.isoformat(),
                })

    def test_inactive_owner(self):
        """An inactive account's grant is indistinguishable from an invalid credential."""
        owner = SMMTestUsers().user1
        raw, _ = create_api_token(owner)
        owner.is_active = False
        owner.save(update_fields=['is_active'])
        response = self.client.get('/tokens/current/', HTTP_X_API_KEY=raw)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response['WWW-Authenticate'], 'Bearer')
        self.assertEqual(response.json(), self.client.get('/tokens/current/', HTTP_X_API_KEY='invalid').json())

    def test_inspection(self):
        """Only a live header credential can see its own limited metadata."""
        users = SMMTestUsers()
        url = '/tokens/current/'
        mission = MissionFunctions(users).create_mission('Info').get_object()
        reader, _ = create_api_token(users.user1)
        writer, token = create_api_token(users.user1, scope_type='mission', mission=mission, can_read=False, can_write=True)
        self.assertEqual(users.client1.get(url).status_code, 401)
        self.assertEqual(self.client.get(url, {'token': reader}).status_code, 403)
        self.assertEqual(self.client.get(url, HTTP_AUTHORIZATION=f'Bearer {reader}').json()['scope_type'], 'global')
        response = self.client.get(url, HTTP_X_API_KEY=writer)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(response.json(), {
            'scope_type': 'mission', 'mission_id': mission.pk, 'asset_id': None, 'organization_id': None,
            'can_read': False, 'can_write': True, 'can_admin': False, 'expires': None,
        })
        self.assertEqual(self.client.get('/tokens/', HTTP_X_API_KEY=writer).status_code, 403)
        self.assertEqual(self.client.post(url, HTTP_X_API_KEY=writer).status_code, 405)
        for changes in ({'expires': timezone.now()}, {'expires': None, 'revoked': True}):
            APIToken.objects.filter(pk=token.pk).update(**changes)
            self.assertEqual(self.client.get(url, HTTP_X_API_KEY=writer).status_code, 401)
