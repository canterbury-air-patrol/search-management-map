"""
Tests for API token scope enforcement on the asset list endpoint.
"""

from django.test import Client, TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from mission.tests import MissionFunctions
from organization.models import Organization, OrganizationAsset
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers

from .models import (
    SCOPE_ALL_ASSETS,
    SCOPE_ALL_MISSIONS,
    SCOPE_ALL_ORGANIZATIONS,
    SCOPE_ASSET,
    SCOPE_GLOBAL,
    SCOPE_MISSION,
    SCOPE_ORGANIZATION,
)
from .test_helpers import create_api_token


def bearer(raw):
    """
    Return Authorization header kwargs for the raw token.
    """
    return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}


class AssetListTokenScopeTestCase(TestCase):
    # pylint: disable=too-many-instance-attributes
    """
    A readable token should only enumerate the assets its scope names.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.assets = AssetsHelpers(self.smm)
        self.orgs = OrganizationFunctions(self.smm)
        self.client = Client()

        self.asset1 = self.assets.create_asset(name='asset1')
        self.asset2 = self.assets.create_asset(name='asset2')
        self.asset3 = self.assets.create_asset(name='asset3')

        self.organization = self.orgs.create_organization('asset list scope org')
        self.organization.add_asset(self.asset1)

    def asset_names(self, raw):
        """
        Return the set of asset names visible to a token.
        """
        response = self.client.get('/assets/', **bearer(raw), HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 200)
        return {asset['name'] for asset in response.json()['assets']}

    def test_asset_scoped_token_sees_only_its_asset(self):
        """
        An asset-scoped token sees only its selected asset.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ASSET, asset=self.asset1)
        self.assertEqual(self.asset_names(raw), {'asset1'})

    def test_organization_scoped_token_sees_only_organization_assets(self):
        """
        An organization-scoped token sees only assets in that organization.
        """
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_ORGANIZATION, organization_id=self.organization.org_id,
        )
        self.assertEqual(self.asset_names(raw), {'asset1'})

    def test_organization_qualified_all_assets_token_sees_only_organization_assets(self):
        """
        An organization-qualified all_assets token cannot see assets in
        another organization (or unassociated assets).
        """
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_ALL_ASSETS, organization_id=self.organization.org_id,
        )
        self.assertEqual(self.asset_names(raw), {'asset1'})

    def test_unqualified_all_assets_token_sees_every_owned_asset(self):
        """
        An unqualified all_assets token keeps its existing, broader behavior.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_ASSETS)
        self.assertEqual(self.asset_names(raw), {'asset1', 'asset2', 'asset3'})

    def test_all_organizations_requires_active_links_for_list_and_detail(self):
        """Unlinked assets and links lost through removal or soft deletion are out of scope."""
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_ORGANIZATIONS)
        other = self.orgs.create_organization('other')
        other.add_asset(self.asset2)
        self.assertEqual(self.asset_names(raw), {'asset1', 'asset2'})
        self.assertEqual(self.client.get(f'/assets/{self.asset1.pk}/', **bearer(raw)).status_code, 200)
        OrganizationAsset.objects.filter(asset=self.asset1).update(removed=timezone.now())
        Organization.objects.filter(pk=other.org_id).update(deleted=timezone.now())
        self.assertEqual(self.asset_names(raw), set())
        for asset in (self.asset1, self.asset2, self.asset3):
            with self.subTest(asset=asset.pk):
                self.assertEqual(self.client.get(f'/assets/{asset.pk}/', **bearer(raw)).status_code, 403)

    def test_global_token_sees_every_owned_asset(self):
        """
        A global token keeps its existing, unrestricted behavior.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_GLOBAL)
        self.assertEqual(self.asset_names(raw), {'asset1', 'asset2', 'asset3'})

    def test_unrelated_asset_scoped_token_sees_nothing(self):
        """
        An asset token for an asset the owner doesn't hold sees no assets.
        """
        other_owner_asset = self.assets.create_asset(name='other owner asset', owner=self.smm.user2)
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ASSET, asset=other_owner_asset)
        self.assertEqual(self.asset_names(raw), set())

    def test_mission_scoped_token_is_rejected(self):
        """
        A mission-scoped token has no mission context on this endpoint.
        """
        mission = MissionFunctions(self.smm).create_mission('asset list scope mission')
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=mission.get_object())

        response = self.client.get('/assets/', **bearer(raw), HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)

    def test_all_missions_scoped_token_is_rejected(self):
        """
        An all_missions-scoped token has no mission context on this endpoint.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS)

        response = self.client.get('/assets/', **bearer(raw), HTTP_ACCEPT='application/json')
        self.assertEqual(response.status_code, 403)
