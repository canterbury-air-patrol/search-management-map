"""
Tests for token scope enforcement on geometry and data aggregate endpoints.
"""

from django.contrib.gis.geos import LineString, Point, Polygon
from django.test import TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from data.models import AssetPointTime, GeoTimeLabel, UserPointTime
from mission.models import MissionOrganization
from mission.tests import MissionFunctions
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS, SCOPE_ASSET, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token, denied_mission_writers


class TokenDataAggregateScopeTestCase(TestCase):
    """
    Tests for token access to mission geometry and cross-mission data endpoints.
    """
    asset_urls = ('/mission/all/assets/', '/mission/current/assets/')

    def setUp(self):
        self.smm = SMMTestUsers()
        self.missions = MissionFunctions(self.smm)
        self.assets = AssetsHelpers(self.smm)
        self.mission = self.missions.create_mission('token data mission')
        self.other_mission = self.missions.create_mission('other token data mission')
        self.asset = self.assets.create_asset()
        self.org = OrganizationFunctions(self.smm).create_organization()
        self.mission.add_organization(self.org)

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def aggregate_urls(self):
        """
        Return representative cross-mission data URLs.
        """
        for group in ('all', 'current'):
            prefix = f'/mission/{group}/data/'
            yield prefix + 'assets/positions/latest/'
            yield prefix + f'assets/{self.asset.pk}/position/history/'
            yield prefix + 'users/positions/latest/'
            yield prefix + f'users/{self.smm.user1.username}/position/history/'
            for kind in ('pois', 'userpolygons', 'userlines'):
                yield prefix + f'{kind}/current/'

    def test_geometry_replacement_requires_write_access_to_source_mission(self):
        """Only a matching writer can create a successor and retire the original."""
        mission = self.mission.get_object()
        self.add_data(self.mission, 172)
        writer, _ = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=mission, can_write=True)
        denied = denied_mission_writers(self.smm, mission, self.other_mission.get_object())
        points = {'points': 3, 'point0_lat': -41, 'point0_lng': 171, 'point1_lat': -42,
                  'point1_lng': 172, 'point2_lat': -41, 'point2_lng': 172}
        for kind, path, fields in (('poi', 'pois', {'lat': -41, 'lon': 171}),
                                   ('line', 'userlines', points), ('polygon', 'userpolygons', points)):
            with self.subTest(kind=kind):
                original = GeoTimeLabel.objects.get(geo_type=kind, mission=mission)
                url = f'/data/{path}/{original.pk}/replace/'
                data = dict(fields, label='updated')
                count = GeoTimeLabel.objects.count()
                for reason, raw, status in denied:
                    self.assertEqual(self.client.post(url, data, **self.bearer(raw)).status_code, status, reason)
                    original.refresh_from_db()
                    self.assertIsNone(original.replaced_by_id)
                    self.assertIsNone(original.replaced_at)
                    self.assertEqual(GeoTimeLabel.objects.count(), count)
                self.assert_replacement(self.client.post(url, data, **self.bearer(writer)), original, count)

    def assert_replacement(self, response, original, count):
        """Check the successor stored in the database matches the GeoJSON result."""
        self.assertEqual(response.status_code, 200)
        original.refresh_from_db()
        self.assertEqual(GeoTimeLabel.objects.count(), count + 1)
        self.assertIsNotNone(original.replaced_at)
        successor = original.replaced_by
        self.assertEqual(successor.mission, original.mission)
        self.assertEqual(successor.created_by, self.smm.user1)
        self.assertEqual(successor.geo_type, original.geo_type)
        self.assertEqual(successor.label, 'updated')
        self.assertEqual(response.json()['features'][0]['id'], successor.pk)

    def test_restricted_tokens_reject_aggregate_reads(self):
        """Resource and asset scopes cannot read cross-mission aggregates."""
        for scope, fields in (
            (SCOPE_MISSION, {'mission': self.mission.get_object()}),
            (SCOPE_ASSET, {'asset': self.asset}),
            (SCOPE_ALL_ASSETS, {}),
            (SCOPE_ORGANIZATION, {'organization_id': self.org.org_id}),
        ):
            raw, _ = create_api_token(self.smm.user1, scope_type=scope, **fields)
            for url in (*self.aggregate_urls(), *self.asset_urls):
                with self.subTest(scope=scope, url=url):
                    self.assertEqual(self.client.get(url, **self.bearer(raw)).status_code, 403)

    def test_asset_metadata_requires_active_organization_link(self):
        """Direct mission membership must not override a revoked organization link."""
        self.mission.add_asset(self.asset)
        self.other_mission.add_organization(OrganizationFunctions(self.smm).create_organization('other'))
        other_asset = self.assets.create_asset(name='other asset')
        self.other_mission.add_asset(other_asset)
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS, organization_id=self.org.org_id)
        headers = self.bearer(raw)
        self.client.force_login(self.smm.user1)
        for url in self.asset_urls:
            with self.subTest(url=url):
                assets = self.client.get(url, **headers).json()['assets']
                self.assertEqual([asset['id'] for asset in assets], [self.asset.pk])

        MissionOrganization.objects.filter(organization_id=self.org.org_id).update(removed=timezone.now())
        for url in self.asset_urls:
            with self.subTest(url=url, removed=True):
                self.assertEqual(self.client.get(url, **headers).json()['assets'], [])
                assets = self.client.get(url).json()['assets']
                self.assertCountEqual([asset['id'] for asset in assets], [self.asset.pk, other_asset.pk])

    def test_asset_metadata_method_permissions(self):
        """HEAD and OPTIONS require the same aggregate read access as GET."""
        allowed, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS)
        restricted, _ = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=self.mission.get_object())
        for url in self.asset_urls:
            for method in (self.client.get, self.client.head, self.client.options):
                with self.subTest(url=url, method=method.__name__):
                    self.assertEqual(method(url).status_code, 302)
                    self.assertEqual(method(url, **self.bearer(allowed)).status_code, 200)
                    self.assertEqual(method(url, **self.bearer(restricted)).status_code, 403)

    def add_data(self, mission, longitude):
        """Use the same asset and user in each mission so latest must filter before deduplication."""
        fields = {'mission': mission.get_object(), 'created_by': self.smm.user1}
        point = Point(longitude, -43)
        AssetPointTime.objects.create(asset=self.asset, geo=point, **fields)
        UserPointTime.objects.create(user=self.smm.user1, geo=point, **fields)
        for kind, geometry in (
            ('poi', point),
            ('line', LineString(point, Point(longitude, -44))),
            ('polygon', Polygon.from_bbox((longitude, -43, longitude + 1, -42))),
        ):
            GeoTimeLabel.objects.create(geo=geometry, label=kind, geo_type=kind, **fields)

    def longitudes(self, url, **headers):
        """Read the first longitude of each returned point, line or polygon."""
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, 200)
        result = []
        for feature in response.json()['features']:
            coords = feature['geometry']['coordinates']
            while isinstance(coords[0], list):
                coords = coords[0]
            result.append(coords[0])
        return result

    def test_organization_token_only_reads_actively_linked_missions(self):
        """A newer position outside the organization must not hide the allowed one."""
        self.other_mission.add_organization(OrganizationFunctions(self.smm).create_organization('other'))
        self.add_data(self.mission, 172)
        self.add_data(self.other_mission, 174)
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS, organization_id=self.org.org_id)
        for url in self.aggregate_urls():
            with self.subTest(url=url):
                self.assertEqual(self.longitudes(url, **self.bearer(raw)), [172])

        MissionOrganization.objects.filter(organization_id=self.org.org_id).update(removed=timezone.now())
        self.assertEqual(self.longitudes('/mission/all/data/pois/current/', **self.bearer(raw)), [])

    def test_unqualified_token_and_session_respect_current_only(self):
        """Both credentials see closed missions only in the all-missions feed."""
        self.add_data(self.mission, 172)
        self.add_data(self.other_mission, 174)
        closed = self.other_mission.get_object()
        closed.closed = timezone.now()
        closed.save()
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS)
        for headers in (self.bearer(raw), {}):
            if not headers:
                self.client.force_login(self.smm.user1)
            for url in self.aggregate_urls():
                with self.subTest(url=url, token=bool(headers)):
                    expected = [174] if url.endswith('/latest/') else [172, 174]
                    if url.startswith('/mission/current/'):
                        expected = [172]
                    self.assertCountEqual(self.longitudes(url, **headers), expected)
