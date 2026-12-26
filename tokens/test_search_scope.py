"""
Tests for token scope enforcement on search endpoints.
"""
# pylint: disable=duplicate-code

from django.contrib.gis.geos import LineString, Point, Polygon
from django.test import Client, TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from data.models import GeoTimeLabel
from mission.models import MissionAsset, MissionOrganization
from mission.tests import MissionFunctions
from organization.models import Organization
from smm.tests import SMMTestUsers
from search.models import Search

from .models import SCOPE_ALL_MISSIONS, SCOPE_ASSET, SCOPE_MISSION
from .test_helpers import create_api_token, denied_mission_writers


class TokenSearchScopeTestCase(TestCase):
    # pylint: disable=too-many-instance-attributes
    """
    Tests for token access to search aggregate and creation endpoints.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.assets = AssetsHelpers(self.smm)
        self.missions = MissionFunctions(self.smm)
        self.asset_type = self.assets.create_asset_type()
        self.mission = self.missions.create_mission('token search mission')
        self.other_mission = self.missions.create_mission('other token search mission')
        self.poi = GeoTimeLabel.objects.create(
            geo=Point(172.5, -43.5),
            created_by=self.smm.user1,
            label='datum',
            geo_type='poi',
            mission=self.mission.get_object(),
        )
        self.other_poi = GeoTimeLabel.objects.create(
            geo=Point(172.6, -43.6),
            created_by=self.smm.user1,
            label='other datum',
            geo_type='poi',
            mission=self.other_mission.get_object(),
        )
        self.client = Client()

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def aggregate_urls(self):
        """
        Return cross-mission search aggregate URLs.
        """
        return (
            '/mission/all/search/notstarted/',
            '/mission/all/search/inprogress/',
            '/mission/all/search/completed/',
            '/mission/current/search/notstarted/',
            '/mission/current/search/inprogress/',
            '/mission/current/search/completed/',
        )

    def sector_data(self, poi):
        """
        Return request data for sector search create/preview.
        """
        return {
            'poi_id': poi.pk,
            'asset_type_id': self.asset_type.pk,
            'sweep_width': 200,
        }

    def test_mission_scoped_token_rejects_aggregate_search_reads(self):
        """
        Mission-scoped tokens cannot read searches across all/current missions.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
        )

        for url in self.aggregate_urls():
            with self.subTest(url=url):
                response = self.client.get(url, **self.bearer(raw))

                self.assertEqual(response.status_code, 403)

    def test_all_missions_token_allows_aggregate_search_reads(self):
        """
        All-missions tokens can read all/current mission search aggregates.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ALL_MISSIONS,
        )

        for url in self.aggregate_urls():
            with self.subTest(url=url):
                response = self.client.get(url, **self.bearer(raw))

                self.assertEqual(response.status_code, 200)

    def assert_search_feature(self, response):
        """Return the single search feature after validating its GeoJSON geometry."""
        self.assertEqual(response.status_code, 200)
        collection = response.json()
        self.assertEqual(collection['type'], 'FeatureCollection')
        self.assertEqual(len(collection['features']), 1)
        feature = collection['features'][0]
        self.assertEqual(feature['type'], 'Feature')
        geometry = feature['geometry']
        self.assertIsInstance(geometry, dict)
        self.assertEqual(geometry['type'], 'LineString')
        self.assertGreaterEqual(len(geometry['coordinates']), 2)
        return feature

    def test_mission_scoped_token_previews_matching_search(self):
        """
        Mission-scoped tokens can preview searches for their mission.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
        )

        response = self.client.get(
            '/search/sector/create/',
            data=self.sector_data(self.poi),
            **self.bearer(raw),
        )

        self.assert_search_feature(response)
        self.assertEqual(Search.objects.count(), 0)

    def test_out_of_scope_datum_looks_missing(self):
        """Neither preview nor creation discloses another mission's datum."""
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_MISSION, mission=self.poi.mission, can_write=True,
        )
        for method in (self.client.get, self.client.post):
            for pk in (self.other_poi.pk, 0):
                with self.subTest(method=method.__name__, pk=pk):
                    data = dict(self.sector_data(self.poi), poi_id=pk)
                    response = method('/search/sector/create/', data=data, **self.bearer(raw))
                    self.assertEqual(response.status_code, 404)
        self.assertFalse(Search.objects.exists())

    def test_read_only_token_rejects_search_create(self):
        """
        Read-only mission tokens cannot save new searches.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
            can_write=False,
        )

        response = self.client.post(
            '/search/sector/create/',
            data=self.sector_data(self.poi),
            **self.bearer(raw),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Search.objects.count(), 0)

    def test_asset_operator_reads_only_current_search_without_mission_membership(self):
        """An asset can fetch its waypoints until the assignment or search ends."""
        asset = self.assets.create_asset(asset_type=self.asset_type, owner=self.smm.user2)
        assignment = MissionAsset.objects.create(mission=self.poi.mission, asset=asset, creator=self.smm.user1)
        raw, _ = create_api_token(self.smm.user2, scope_type=SCOPE_ASSET, asset=asset, can_write=True)
        headers = dict(self.bearer(raw), HTTP_ACCEPT='application/json')
        saved = self.smm.client1.post('/search/sector/create/', self.sector_data(self.poi))
        feature = self.assert_search_feature(saved)
        url = f"/search/{feature['id']}/"
        self.assertIn(self.client.get(url, **headers).status_code, (403, 404))
        self.assertEqual(self.client.post(url + 'begin/', {'asset_id': asset.pk}, **headers).status_code, 200)
        self.assertEqual(self.assert_search_feature(self.client.get(url, **headers))['geometry'], feature['geometry'])
        other = self.assets.create_asset(name='Other', asset_type=self.asset_type, owner=self.smm.user2)
        wrong, _ = create_api_token(self.smm.user2, scope_type=SCOPE_ASSET, asset=other)
        self.assertIn(self.client.get(url, HTTP_ACCEPT='application/json', **self.bearer(wrong)).status_code, (403, 404))
        self.assertIn(self.client.get(url, **self.bearer(raw)).status_code, (403, 404))
        self.assertIn(self.client.delete(url, **headers).status_code, (403, 404))

        assignment.removed = timezone.now()
        assignment.save()
        self.assertIn(self.client.get(url, **headers).status_code, (403, 404))
        assignment.removed = None
        assignment.save()
        self.assertEqual(self.client.post(url + 'finished/', {'asset_id': asset.pk}, **headers).status_code, 200)
        self.assertIn(self.client.get(url, **headers).status_code, (403, 404))

    def test_search_route_requires_read_permission_and_operator_rights(self):
        """A matching asset scope alone cannot grant access to search geometry."""
        asset = self.assets.create_asset(asset_type=self.asset_type, owner=self.smm.user2)
        MissionAsset.objects.create(mission=self.poi.mission, asset=asset, creator=self.smm.user1)
        search_id = self.create_search_pair(None, None)[0]
        Search.objects.get(pk=search_id).set_inprogress_by(asset, self.smm.user2)
        reader, _ = create_api_token(self.smm.user2, scope_type=SCOPE_ASSET, asset=asset)
        writer, _ = create_api_token(self.smm.user2, scope_type=SCOPE_ASSET, asset=asset, can_read=False, can_write=True)
        member, _ = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=self.poi.mission)
        nonoperator, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ASSET, asset=asset)
        for token, expected in ((reader, 200), (writer, 403), (member, 200), (nonoperator, 403)):
            response = self.client.get(f'/search/{search_id}/', HTTP_ACCEPT='application/json', **self.bearer(token))
            self.assertEqual(response.status_code, expected)

    def test_queue_changes_require_write_access_to_search_mission(self):
        """Denied queue and unqueue requests must leave the stored state intact."""
        saved = self.smm.client1.post('/search/sector/create/', self.sector_data(self.poi))
        search = Search.objects.get(pk=self.assert_search_feature(saved)['id'])
        url = f'/search/{search.pk}/queue/'
        writer, _ = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=self.poi.mission, can_write=True)
        denied = denied_mission_writers(self.smm, self.poi.mission, self.other_poi.mission)

        for method, queued in ((self.client.post, True), (self.client.delete, False)):
            before = search.queued_at
            for reason, raw, status in denied:
                with self.subTest(method=method.__name__, reason=reason):
                    self.assertEqual(method(url, **self.bearer(raw)).status_code, status)
                    search.refresh_from_db()
                    self.assertEqual(search.queued_at, before)
            self.assertContains(method(url, **self.bearer(writer)), 'Success')
            search.refresh_from_db()
            self.assertEqual(search.queued_at is not None, queued)

    def creation_cases(self):
        """Supply valid inputs for each geometry and search pattern."""
        points = ((172.5, -43.5), (172.5, -43.6), (172.6, -43.6), (172.6, -43.5), (172.5, -43.5))
        line = GeoTimeLabel.objects.create(
            geo=LineString(points[:2]), geo_type='line', label='track',
            created_by=self.smm.user1, mission=self.poi.mission,
        )
        polygon = GeoTimeLabel.objects.create(
            geo=Polygon(points), geo_type='polygon', label='area',
            created_by=self.smm.user1, mission=self.poi.mission,
        )
        return (
            ('sector/create', self.poi, {'poi_id': self.poi.pk}),
            ('expandingbox/create', self.poi, {'poi_id': self.poi.pk, 'iterations': 2}),
            ('trackline/create', line, {'line_id': line.pk}),
            ('shoreline/create', line, {'line_id': line.pk}),
            ('creepingline/create/track', line, {'line_id': line.pk, 'width': 1000}),
            ('creepingline/create/polygon', polygon, {'poly_id': polygon.pk}),
        )

    def test_creation_permissions(self):
        """Only tokens with both permissions may save and receive datum geometry."""
        scope = {'scope_type': SCOPE_MISSION, 'mission': self.poi.mission, 'can_write': True}
        writer, _ = create_api_token(self.smm.user1, can_read=False, **scope)
        reader_writer, _ = create_api_token(self.smm.user1, **scope)
        for path, datum, params in self.creation_cases():
            with self.subTest(path=path):
                url = f'/search/{path}/'
                data = dict(params, asset_type_id=self.asset_type.pk, sweep_width=200)
                count = Search.objects.count()
                self.assertEqual(self.client.post(url, data=data, **self.bearer(writer)).status_code, 403)
                preview = self.client.get(url, data=data, **self.bearer(reader_writer))
                preview_feature = self.assert_search_feature(preview)
                self.assertEqual(Search.objects.count(), count)
                saved = self.client.post(url, data=data, **self.bearer(reader_writer))
                saved_feature = self.assert_search_feature(saved)
                self.assertEqual(Search.objects.count(), count + 1)
                self.assert_saved_search(datum, preview_feature, saved_feature)

    def assert_saved_search(self, datum, preview_feature, saved_feature):
        """Verify the response matches both the preview and the newly stored search."""
        search = Search.objects.latest('pk')
        self.assertEqual(search.datum, datum)
        self.assertEqual(saved_feature['id'], search.pk)
        self.assertEqual(saved_feature['geometry'], preview_feature['geometry'])
        # Allow for rounding when coordinates are serialized to GeoJSON.
        line = LineString(saved_feature['geometry']['coordinates'])
        self.assertTrue(search.geo.equals_exact(line, 1e-9))

    def test_organization_limited_aggregates(self):
        """Only active links to the selected organization grant aggregate access."""
        org = Organization.objects.create(name='Search team', creator=self.smm.user1)
        MissionOrganization.objects.create(mission=self.poi.mission, organization=org, creator=self.smm.user1)
        MissionOrganization.objects.create(
            mission=self.other_poi.mission, organization=org, creator=self.smm.user1, removed=timezone.now(),
        )
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS, organization=org)
        unrestricted, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_MISSIONS)
        now = timezone.now()
        for state, started, finished in (('notstarted', None, None), ('inprogress', now, None), ('completed', now, now)):
            ids = self.create_search_pair(started, finished)
            for group in ('all', 'current'):
                url = f'/mission/{group}/search/{state}/'
                for token, expected in ((raw, ids[:1]), (unrestricted, ids)):
                    with self.subTest(url=url, expected=expected):
                        response = self.client.get(url, **self.bearer(token))
                        self.assertEqual(response.status_code, 200)
                        self.assertCountEqual([item['id'] for item in response.json()['features']], expected)

    def create_search_pair(self, started, finished):
        """Create one search in each mission in the same lifecycle state."""
        ids = []
        for poi in (self.poi, self.other_poi):
            search = Search.objects.create(
                geo=LineString((172.5, -43.5), (172.6, -43.6)), mission=poi.mission, datum=poi,
                created_by=self.smm.user1, created_for=self.asset_type, sweep_width=200,
                inprogress_at=started, completed_at=finished,
            )
            ids.append(search.pk)
        return ids
