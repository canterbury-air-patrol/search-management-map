"""
Tests for token-authenticated admin replacement APIs.
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.db import connections
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from organization.models import Organization, OrganizationMember
from smm.tests import SMMTestUsers

from assets.models import AssetStatusValue, AssetType, AssetTypeCreation
from mission.models import Mission, MissionAssetStatusValue

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_ORGANIZATIONS, SCOPE_GLOBAL, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token


class TokenAdminCatalogAPITestCase(TestCase):
    """
    Tests for asset catalog creation APIs.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.client = Client()
        self.organization = Organization.objects.create(
            name='admin api org',
            creator=self.smm.user1,
        )
        OrganizationMember.objects.create(
            organization=self.organization,
            user=self.smm.user1,
            added_by=self.smm.user1,
            role='A',
        )

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def write_token(self, **kwargs):
        """
        Return a raw write-enabled token for user1.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=kwargs.pop("scope_type", SCOPE_GLOBAL),
            can_write=True,
            **kwargs,
        )
        return raw

    def test_write_token_creates_asset_type(self):
        """
        A write-enabled token for an org admin can create asset types.
        """
        response = self.client.post('/assets/types/', data={
            'name': 'Helicopter',
            'description': 'Rotary-wing aircraft',
        }, **self.bearer(self.write_token()))

        self.assertEqual(response.status_code, 201)
        asset_type = AssetType.objects.get(pk=response.json()['id'])
        self.assertEqual(asset_type.name, 'Helicopter')
        self.assertEqual(asset_type.description, 'Rotary-wing aircraft')

    def test_write_token_creates_asset_status_value(self):
        """
        A write-enabled token for an org admin can create asset status values.
        """
        response = self.client.post('/assets/status/values/', data={
            'name': 'Maintenance',
            'description': 'Unavailable for tasking',
            'inop': 'true',
        }, **self.bearer(self.write_token()))

        self.assertEqual(response.status_code, 201)
        value = AssetStatusValue.objects.get(pk=response.json()['id'])
        self.assertEqual(value.name, 'Maintenance')
        self.assertTrue(value.inop)

    def test_write_token_creates_mission_asset_status_value(self):
        """
        A write-enabled token for an org admin can create mission status values.
        """
        response = self.client.post('/mission/asset/status/values/', data={
            'name': 'Searching',
            'description': 'Assigned to a search',
        }, **self.bearer(self.write_token()))

        self.assertEqual(response.status_code, 201)
        value = MissionAssetStatusValue.objects.get(pk=response.json()['id'])
        self.assertEqual(value.name, 'Searching')
        self.assertEqual(value.description, 'Assigned to a search')

    def test_read_only_token_rejects_catalog_writes(self):
        """
        Read-only tokens cannot create catalog records.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_GLOBAL,
            can_write=False,
        )

        response = self.client.post('/assets/types/', data={
            'name': 'Blocked',
        }, **self.bearer(raw))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AssetType.objects.filter(name='Blocked').exists())

    def test_mission_scoped_token_rejects_catalog_writes(self):
        """
        Mission-scoped tokens cannot create global asset catalog records.
        """
        mission = Mission.objects.create(mission_name='scoped mission', creator=self.smm.user1)
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=mission,
            can_write=True,
        )

        response = self.client.post('/assets/status/values/', data={
            'name': 'Blocked',
        }, **self.bearer(raw))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AssetStatusValue.objects.filter(name='Blocked').exists())

    def test_session_org_admin_creates_catalog_record(self):
        """
        Session-authenticated organization admins can create catalog records.
        """
        response = self.smm.client1.post('/mission/asset/status/values/', data={
            'name': 'Available',
            'description': 'Ready',
        })

        self.assertEqual(response.status_code, 201)
        self.assertTrue(MissionAssetStatusValue.objects.filter(name='Available').exists())

    def test_non_admin_user_rejects_catalog_write(self):
        """
        Users without org admin membership cannot create catalog records.
        """
        response = self.smm.client2.post('/assets/types/', data={
            'name': 'Blocked',
        })

        self.assertEqual(response.status_code, 403)
        self.assertFalse(AssetType.objects.filter(name='Blocked').exists())

    catalogs = (
        ('/assets/types/', AssetType),
        ('/assets/status/values/', AssetStatusValue),
        ('/mission/asset/status/values/', MissionAssetStatusValue),
    )

    def test_collection_scopes_create_from_json(self):
        """Unrestricted collection tokens can write all three shared catalogs."""
        for scope in (SCOPE_ALL_ASSETS, SCOPE_ALL_ORGANIZATIONS):
            headers = self.bearer(self.write_token(scope_type=scope))
            for url, model in self.catalogs:
                with self.subTest(scope=scope, url=url):
                    data = {'name': f'  {scope}  ', 'description': 'From JSON'}
                    if model is AssetStatusValue:
                        data['inop'] = True
                    response = self.client.post(url, data, content_type='application/json', **headers)
                    self.assertEqual(response.status_code, 201)
                    entry = model.objects.get(pk=response.json()['id'])
                    self.assertEqual(entry.name, scope)
                    self.assertEqual(entry.description, 'From JSON')
                    if model is AssetStatusValue:
                        self.assertTrue(entry.inop)

    def test_organization_restricted_tokens_cannot_write_shared_catalogs(self):
        """Admin membership in the token organization cannot broaden its scope."""
        for scope in (SCOPE_ORGANIZATION, SCOPE_ALL_ASSETS):
            raw = self.write_token(scope_type=scope, organization=self.organization)
            for url, model in self.catalogs:
                with self.subTest(scope=scope, url=url):
                    response = self.client.post(url, {'name': 'Restricted'}, **self.bearer(raw))
                    self.assertEqual(response.status_code, 403)
                    self.assertFalse(model.objects.filter(name='Restricted').exists())

    def test_removed_admin_cannot_write(self):
        """Removing the admin membership takes effect for existing tokens."""
        raw = self.write_token()
        OrganizationMember.objects.filter(user=self.smm.user1).update(removed=timezone.now())
        response = self.client.post('/assets/types/', {'name': 'Removed'}, **self.bearer(raw))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(AssetType.objects.filter(name='Removed').exists())

    def test_duplicate_status_preserves_existing_record(self):
        """A retry cannot replace the original description or availability."""
        headers = self.bearer(self.write_token())
        for url, model in self.catalogs[1:]:
            with self.subTest(url=url):
                original = model.objects.create(name='Busy', description='Original')
                response = self.client.post(url, {'name': ' Busy ', 'description': 'Changed', 'inop': 'true'}, **headers)
                self.assertEqual(response.status_code, 409)
                original.refresh_from_db()
                self.assertEqual(original.description, 'Original')
                if model is AssetStatusValue:
                    self.assertFalse(original.inop)

    def test_invalid_catalog_names(self):
        """Reject missing, blank, non-text and oversized names at each endpoint."""
        headers = self.bearer(self.write_token())
        for url, model in self.catalogs:
            limit = model._meta.get_field('name').max_length
            count = model.objects.count()
            for data in ({}, {'name': '  '}, {'name': 12}, {'name': 'x' * (limit + 1)}):
                with self.subTest(url=url, data=data):
                    response = self.client.post(url, data, content_type='application/json', **headers)
                    self.assertEqual(response.status_code, 400)
            self.assertEqual(model.objects.count(), count)

    def test_invalid_json_input(self):
        """Malformed bodies and invalid optional fields are client errors."""
        headers = self.bearer(self.write_token())
        for body, message in (
                ('{', 'Invalid JSON'),
                ('[]', 'Expected a JSON object'),
                ({'name': 'Test', 'description': []}, 'description must be text without null bytes'),
                ({'name': 'Test', 'inop': 'maybe'}, 'inop must be a boolean')):
            with self.subTest(body=body):
                response = self.client.post('/assets/status/values/', body, content_type='application/json', **headers)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json(), {'error': message})
        self.assertFalse(AssetStatusValue.objects.filter(name='Test').exists())

    def test_deleted_organization_cannot_authorize_creation_or_retry(self):
        """A retained membership in a deleted organization grants no access."""
        headers = self.bearer(self.write_token())
        key = {'HTTP_IDEMPOTENCY_KEY': 'before-deletion'}
        url = '/assets/types/'
        data = {'name': 'Before deletion'}
        self.assertEqual(self.client.post(url, data, **key, **headers).status_code, 201)
        self.organization.deleted = timezone.now()
        self.organization.save(update_fields=['deleted'])
        for client, auth in ((self.client, headers), (self.smm.client1, {})):
            self.assertEqual(client.post(url, data, **key, **auth).status_code, 403)
            for path, model in self.catalogs:
                response = client.post(path, {'name': 'After deletion'}, **auth)
                self.assertEqual(response.status_code, 403)
                self.assertFalse(model.objects.filter(name='After deletion').exists())

    def test_asset_type_retry_across_urls(self):
        """Validated fields and the owner identify retries across formats and URLs."""
        headers = dict(self.bearer(self.write_token()), HTTP_IDEMPOTENCY_KEY='flight')
        data = {'name': 'Helicopter', 'description': 'Rotary'}
        first = self.client.post('/assets/types/', data, **headers)
        self.assertEqual(first.status_code, 201)
        retry = self.smm.client1.post('/assets/assettypes/', dict(data, name=' Helicopter '),
                                      content_type='application/json', HTTP_IDEMPOTENCY_KEY='flight')
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json(), first.json())
        changed = self.client.post('/assets/types/', dict(data, description='Changed'), **headers)
        self.assertEqual(changed.status_code, 409)
        entry = AssetType.objects.get(name='Helicopter')
        self.assertEqual(entry.description, 'Rotary')
        entry.delete()
        self.assertEqual(self.client.post('/assets/types/', data, **headers).status_code, 410)
        self.assertFalse(AssetType.objects.filter(name='Helicopter').exists())

    def test_independent_asset_type_requests(self):
        """Different owners and unkeyed requests can still use the same name."""
        OrganizationMember.objects.create(organization=self.organization, user=self.smm.user2,
                                          added_by=self.smm.user1, role='A')
        data = {'name': 'Shared'}
        for client in (self.smm.client1, self.smm.client2):
            response = client.post('/assets/types/', data, HTTP_IDEMPOTENCY_KEY='shared')
            self.assertEqual(response.status_code, 201)
        self.assertEqual(self.smm.client1.post('/assets/types/', data).status_code, 201)
        self.assertEqual(AssetType.objects.filter(name='Shared').count(), 3)

    def test_failed_asset_type_request_releases_key(self):
        """Invalid requests and rolled-back writes must leave no reservations."""
        post = self.smm.client1.post
        url = '/assets/types/'
        data = {'name': 'Retry'}
        for key in ('', '  ', 'x' * 256):
            self.assertEqual(post(url, data, HTTP_IDEMPOTENCY_KEY=key).status_code, 400)
        with patch.object(AssetType, 'as_object', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            post(url, data, HTTP_IDEMPOTENCY_KEY='retry')
        self.assertFalse(AssetTypeCreation.objects.exists())
        self.assertFalse(AssetType.objects.filter(name='Retry').exists())
        self.assertEqual(post(url, data, HTTP_IDEMPOTENCY_KEY='retry').status_code, 201)


class ConcurrentAssetTypeRetryTests(TransactionTestCase):
    """Exercise the per-owner key constraint across independent transactions."""

    def test_concurrent_asset_type_retry(self):
        """Concurrent submissions must return a single asset type."""
        users = SMMTestUsers()
        org = Organization.objects.create(name='Concurrent', creator=users.user1)
        OrganizationMember.objects.create(organization=org, user=users.user1, added_by=users.user1, role='A')
        barrier = Barrier(2, timeout=10)

        def submit(path):
            try:
                client = Client()
                client.cookies = users.client1.cookies.copy()
                barrier.wait()
                return client.post(path, {'name': 'Concurrent'}, HTTP_IDEMPOTENCY_KEY='same')
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = pool.map(submit, ['/assets/types/', '/assets/assettypes/'])
            retry, first = sorted(responses, key=lambda response: response.status_code)
        self.assertEqual((retry.status_code, first.status_code), (200, 201))
        self.assertEqual(retry.json(), first.json())
        self.assertEqual(AssetType.objects.get(name='Concurrent').pk, first.json()['id'])
