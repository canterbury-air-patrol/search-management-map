"""
Tests for API token access to the organization app's read endpoints.
"""

from django.http import Http404
from django.test import Client, TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from mission.decorators import mission_user_get
from mission.tests import MissionFunctions
from organization.helpers import organization_user_is_asset_radio_operator, organization_user_is_asset_recorder
from organization.models import Organization, OrganizationAsset, OrganizationMember
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_ORGANIZATIONS, SCOPE_ASSET, SCOPE_GLOBAL, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token


def bearer(raw):
    """
    Return Authorization header kwargs for the raw token.
    """
    return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}


class OrganizationTokenAuthTestCase(TestCase):
    # pylint: disable=too-many-instance-attributes
    """
    Tests for token scope enforcement on organization list/detail/asset endpoints.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.orgs = OrganizationFunctions(self.smm)
        self.assets = AssetsHelpers(self.smm)
        self.missions = MissionFunctions(self.smm)
        self.client = Client()

        self.org_a = self.orgs.create_organization('token org a')
        self.org_b = self.orgs.create_organization('token org b')
        self.asset_a = self.assets.create_asset(name='org a asset')
        self.asset_b = self.assets.create_asset(name='org b asset')
        self.org_a.add_asset(self.asset_a)
        self.org_b.add_asset(self.asset_b)
        self.mission = self.missions.create_mission('token org mission')

    def organization_token(self):
        """
        Return a raw organization-scoped token qualified to org_a.
        """
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_ORGANIZATION, organization_id=self.org_a.org_id,
        )
        return raw

    def test_deleted_organization_detail_returns_404(self):
        """Broad tokens and sessions cannot read a deleted organization's details."""
        Organization.objects.filter(pk=self.org_a.org_id).update(deleted=timezone.now())
        url = f'/organization/{self.org_a.org_id}/'
        for scope in (SCOPE_GLOBAL, SCOPE_ALL_ORGANIZATIONS):
            raw, _token = create_api_token(self.smm.user1, scope_type=scope)
            for accept in ('application/json', 'text/html'):
                with self.subTest(scope=scope, accept=accept):
                    response = self.client.get(url, HTTP_ACCEPT=accept, **bearer(raw))
                    self.assertEqual(response.status_code, 404)
        self.assertEqual(self.smm.client1.get(url).status_code, 404)

    def test_deleted_organization_no_longer_contributes_assets(self):
        """Only the shared asset remains visible through the surviving membership."""
        self.org_a.add_asset(self.asset_b)
        Organization.objects.filter(pk=self.org_a.org_id).update(deleted=timezone.now())
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_GLOBAL)
        for response in (
                self.client.get('/organization/assets/', **bearer(raw)),
                self.smm.client1.get('/organization/assets/'),
        ):
            self.assertEqual([asset['id'] for asset in response.json()['assets']], [self.asset_b.pk])

    def test_qualified_all_assets_requires_active_links_and_membership(self):
        """An organization qualifier narrows the assets available through current memberships."""
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_ALL_ASSETS, organization_id=self.org_a.org_id,
        )
        self.org_a.add_asset(self.asset_b)
        OrganizationAsset.objects.filter(organization_id=self.org_a.org_id, asset=self.asset_b).update(removed=timezone.now())
        response = self.client.get('/organization/assets/', **bearer(raw))
        self.assertEqual([asset['id'] for asset in response.json()['assets']], [self.asset_a.pk])

        OrganizationMember.objects.filter(organization_id=self.org_a.org_id, user=self.smm.user1).update(removed=timezone.now())
        response = self.client.get('/organization/assets/', **bearer(raw))
        self.assertEqual(response.json()['assets'], [])

    def test_global_token_reads_organization_endpoints(self):
        """
        A global token can read the organization list, detail, and asset endpoints.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_GLOBAL)

        for url in (
                '/organization/',
                '/organization/?only=mine',
                f'/organization/{self.org_a.org_id}/',
                f'/organization/{self.org_a.org_id}/assets/',
                '/organization/assets/',
        ):
            with self.subTest(url=url):
                response = self.client.get(url, HTTP_ACCEPT='application/json', **bearer(raw))
                self.assertEqual(response.status_code, 200)

    def test_organization_scoped_token_sees_only_its_organization_in_list(self):
        """
        An organization-scoped token only sees its own organization in the list.
        """
        response = self.client.get(
            '/organization/', HTTP_ACCEPT='application/json', **bearer(self.organization_token()),
        )
        org_ids = {org['id'] for org in response.json()['organizations']}
        self.assertIn(int(self.org_a.org_id), org_ids)
        self.assertNotIn(int(self.org_b.org_id), org_ids)

    def test_filtered_membership_list(self):
        """The membership filter cannot widen the token scope."""
        response = self.client.get(
            '/organization/?only=mine', HTTP_ACCEPT='application/json', **bearer(self.organization_token()),
        )
        self.assertEqual([org['id'] for org in response.json()['organizations']], [int(self.org_a.org_id)])

    def test_organization_scoped_token_reads_matching_organization_detail(self):
        """
        An organization-scoped token can read its own organization's detail.
        """
        response = self.client.get(
            f'/organization/{self.org_a.org_id}/', HTTP_ACCEPT='application/json', **bearer(self.organization_token()),
        )
        self.assertEqual(response.status_code, 200)

    def test_organization_scope_hides_other_and_missing_ids(self):
        """A scoped lookup gives the same result for unrelated and absent organizations."""
        raw = self.organization_token()
        for org_id in (self.org_b.org_id, 0):
            for suffix in ('', 'assets/'):
                url = f'/organization/{org_id}/{suffix}'
                for method in (self.client.get, self.client.head, self.client.options):
                    with self.subTest(url=url, method=method.__name__):
                        self.assertEqual(method(url, **bearer(raw)).status_code, 404)

    def test_safe_methods_keep_read_scope_and_do_not_enable_writes(self):
        """HEAD and OPTIONS require the same scope as GET, and POST remains session-only."""
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_GLOBAL, can_write=True)
        mission_raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=self.mission.get_object())
        for url in ('/organization/', '/organization/assets/', f'/organization/{self.org_a.org_id}/',
                    f'/organization/{self.org_a.org_id}/assets/'):
            with self.subTest(url=url):
                self.assertEqual(self.client.head(url, **bearer(raw)).status_code, 200)
                response = self.client.options(url, **bearer(raw))
                self.assertEqual(response.status_code, 200)
                self.assertIn('HEAD', response['Allow'])
                self.assertEqual(self.client.head(url, **bearer(mission_raw)).status_code, 403)
                self.assertEqual(self.client.options(url, **bearer(mission_raw)).status_code, 403)
        self.assertEqual(self.client.post('/organization/', {'name': 'blocked'}, **bearer(raw)).status_code, 403)

    def test_deleted_organization_revokes_management_and_inherited_roles(self):
        """Retained memberships cannot authorize management, asset operations or mission access."""
        self.org_a.add_user(self.smm.user2.username, role='A')
        self.mission.add_organization(self.org_a)
        user = self.smm.user2
        mission_id = self.mission.get_object().pk
        self.assertEqual(mission_user_get(mission_id, user).user, user)
        self.assertTrue(organization_user_is_asset_radio_operator(user, self.asset_a))
        self.assertTrue(organization_user_is_asset_recorder(user, self.asset_a))
        Organization.objects.filter(pk=self.org_a.org_id).update(deleted=timezone.now())
        self.assertEqual(self.org_a.add_user(user.username).status_code, 404)
        self.assertEqual(self.org_a.add_asset(self.asset_b).status_code, 404)
        self.assertEqual(self.org_a.get_radio_operator_ui().status_code, 404)
        self.assertFalse(organization_user_is_asset_radio_operator(user, self.asset_a))
        self.assertFalse(organization_user_is_asset_recorder(user, self.asset_a))
        with self.assertRaises(Http404):
            mission_user_get(mission_id, user)

    def test_organization_scoped_token_reads_matching_organization_assets(self):
        """
        An organization-scoped token can read its own organization's asset list.
        """
        response = self.client.get(
            f'/organization/{self.org_a.org_id}/assets/', HTTP_ACCEPT='application/json',
            **bearer(self.organization_token()),
        )
        self.assertEqual(response.status_code, 200)

    def test_asset_scopes_do_not_grant_organization_link_metadata(self):
        """Asset scopes can read assets via memberships without reading organization metadata."""
        for scope, fields in (
                (SCOPE_ASSET, {'asset': self.asset_a}),
                (SCOPE_ALL_ASSETS, {'organization_id': self.org_a.org_id}),
                (SCOPE_ALL_ASSETS, {}),
        ):
            raw, _token = create_api_token(self.smm.user1, scope_type=scope, **fields)
            with self.subTest(scope=scope, fields=fields):
                response = self.client.get('/organization/assets/', **bearer(raw))
                self.assertIn(self.asset_a.pk, [asset['id'] for asset in response.json()['assets']])
                for org_id in (self.org_a.org_id, 0):
                    response = self.client.get(f'/organization/{org_id}/assets/', **bearer(raw))
                    self.assertEqual(response.status_code, 403)

    def test_organization_scoped_token_restricts_membership_asset_list(self):
        """
        An organization-scoped token only sees its own organization's assets
        on the membership-derived asset list.
        """
        response = self.client.get(
            '/organization/assets/', HTTP_ACCEPT='application/json', **bearer(self.organization_token()),
        )
        asset_ids = {asset['id'] for asset in response.json()['assets']}
        self.assertIn(self.asset_a.pk, asset_ids)
        self.assertNotIn(self.asset_b.pk, asset_ids)

    def test_mission_scoped_token_rejects_organization_endpoints(self):
        """
        A mission-scoped token has no meaning on organization endpoints.
        """
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_MISSION, mission=self.mission.get_object(),
        )

        for url in (
                '/organization/',
                f'/organization/{self.org_a.org_id}/',
                f'/organization/{self.org_a.org_id}/assets/',
                '/organization/assets/',
        ):
            with self.subTest(url=url):
                response = self.client.get(url, HTTP_ACCEPT='application/json', **bearer(raw))
                self.assertEqual(response.status_code, 403)

    def test_asset_scoped_token_rejects_organization_list_and_detail(self):
        """
        An asset-scoped token cannot read the organization list or detail.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ASSET, asset=self.asset_a)

        self.assertEqual(self.client.get('/organization/', **bearer(raw)).status_code, 403)
        for url in ('/organization/', f'/organization/{self.org_a.org_id}/'):
            with self.subTest(url=url):
                response = self.client.get(url, HTTP_ACCEPT='application/json', **bearer(raw))
                self.assertEqual(response.status_code, 403)

    def test_all_organizations_token_reads_both_organizations(self):
        """
        An all_organizations token keeps seeing every organization the owner can.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_ORGANIZATIONS)

        response = self.client.get('/organization/', HTTP_ACCEPT='application/json', **bearer(raw))

        org_ids = {org['id'] for org in response.json()['organizations']}
        self.assertIn(int(self.org_a.org_id), org_ids)
        self.assertIn(int(self.org_b.org_id), org_ids)

    def test_session_auth_still_reads_organization_endpoints(self):
        """
        Session-authenticated requests are unaffected by the token-auth opt-in.
        """
        for url in (
                '/organization/',
                f'/organization/{self.org_a.org_id}/',
                f'/organization/{self.org_a.org_id}/assets/',
                '/organization/assets/',
        ):
            with self.subTest(url=url):
                response = self.smm.client1.get(url, HTTP_ACCEPT='application/json')
                self.assertEqual(response.status_code, 200)
