"""Search creation retries must not duplicate work or timeline events."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.gis.geos import LineString, Point, Polygon
from django.db import connections
from django.test import Client, TestCase, TransactionTestCase

from assets.tests import AssetsHelpers
from data.models import GeoTimeLabel
from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers
from timeline.models import TimeLineEntry
from tokens.test_helpers import create_api_token

from .models import Search, SearchCreation


SECTOR = '/search/sector/create/'
KEY = {'HTTP_IDEMPOTENCY_KEY': 'first-request'}


class SearchRetryFixture:
    """Create an open mission with a datum for sector searches."""
    def setUp(self):  # pylint: disable=invalid-name
        """Prepare the same request for both Django test case types."""
        self.smm = SMMTestUsers()
        self.mission = MissionFunctions(self.smm).create_mission('Retry test')
        poi = self.datum('poi', Point(172.5, -43.5))
        self.data = {'poi_id': poi.pk, 'asset_type_id': AssetsHelpers(self.smm).create_asset_type().pk, 'sweep_width': 200}

    def datum(self, kind, geometry):
        """Create a datum in the test mission."""
        return GeoTimeLabel.objects.create(
            geo=geometry, geo_type=kind, label=kind, created_by=self.smm.user1, mission=self.mission.get_object(),
        )


class SearchRetryTests(SearchRetryFixture, TestCase):
    """Exercise the public retry contract for sessions and tokens."""

    def test_all_patterns_return_original_search(self):
        """Every creation route accepts a key and avoids duplicate timeline entries."""
        points = ((172.5, -43.5), (172.5, -43.6), (172.6, -43.6), (172.6, -43.5), (172.5, -43.5))
        line = self.datum('line', LineString(points[:2]))
        polygon = self.datum('polygon', Polygon(points))
        cases = (
            ('sector/create', {'poi_id': self.data['poi_id']}),
            ('expandingbox/create', {'poi_id': self.data['poi_id'], 'iterations': 2}),
            ('trackline/create', {'line_id': line.pk}),
            ('shoreline/create', {'line_id': line.pk}),
            ('creepingline/create/track', {'line_id': line.pk, 'width': 1000}),
            ('creepingline/create/polygon', {'poly_id': polygon.pk}),
        )
        raw, _ = create_api_token(self.smm.user1, can_write=True)
        events = TimeLineEntry.objects.count()
        for path, fields in cases:
            with self.subTest(path=path):
                data = dict(fields, asset_type_id=self.data['asset_type_id'], sweep_width=200)
                headers = {'HTTP_AUTHORIZATION': f'Bearer {raw}', 'HTTP_IDEMPOTENCY_KEY': path}
                url = f'/search/{path}/'
                first = self.client.post(url, data, **headers)
                retry = self.client.post(url, data, **headers)
                self.assertEqual(first.status_code, 200)
                self.assertEqual(retry.status_code, 200)
                self.assertEqual(first.json()['features'][0]['id'], retry.json()['features'][0]['id'])
        self.assertEqual(Search.objects.count(), len(cases))
        self.assertEqual(TimeLineEntry.objects.count(), events + len(cases))

    def test_session_retry_and_conflicts(self):
        """Changes in form order and CSRF token are harmless, changed inputs conflict."""
        post = self.smm.client1.post
        first = post(SECTOR, self.data, **KEY)
        reordered = dict(reversed(self.data.items()), csrfmiddlewaretoken='fresh')
        self.assertEqual(post(SECTOR, reordered, **KEY).json(), first.json())
        self.assertEqual(post(SECTOR, dict(self.data, sweep_width=400), **KEY).status_code, 409)
        box = dict(self.data, iterations=2)
        self.assertEqual(post('/search/expandingbox/create/', box, **KEY).status_code, 409)
        self.assertEqual(Search.objects.count(), 1)
        self.mission.close()
        self.assertEqual(post(SECTOR, self.data, **KEY).status_code, 403)

    def test_expanding_box_uses_parsed_inputs(self):
        """Equivalent numbers, defaults and unused fields do not change the search."""
        url = '/search/expandingbox/create/'
        data = dict(self.data, iterations=2)
        post = self.smm.client1.post
        first = post(url, data, **KEY)
        equivalent = dict(data, sweep_width='200.0', first_bearing=0, unused='ignored')
        self.assertEqual(post(url, equivalent, **KEY).json(), first.json())
        for change in ({'iterations': 3}, {'first_bearing': 90}):
            self.assertEqual(post(url, {**data, **change}, **KEY).status_code, 409)
        self.assertEqual(Search.objects.count(), 1)

    def test_creeping_line_width_conflict(self):
        """Track width affects the search independently of sweep width."""
        line = self.datum('line', LineString((172.5, -43.5), (172.5, -43.6)))
        url = '/search/creepingline/create/track/'
        data = {'line_id': line.pk, 'asset_type_id': self.data['asset_type_id'], 'sweep_width': 200, 'width': 1000}
        post = self.smm.client1.post
        self.assertEqual(post(url, data, **KEY).status_code, 200)
        self.assertEqual(post(url, dict(data, width=1200), **KEY).status_code, 409)

    def test_deleted_search_keeps_key_reserved(self):
        """A matching retry reports deletion without recreating the search."""
        post = self.smm.client1.post
        self.assertEqual(post(SECTOR, self.data, **KEY).status_code, 200)
        self.assertTrue(Search.objects.get().delete(self.smm.user1))
        events = TimeLineEntry.objects.count()
        self.assertEqual(post(SECTOR, self.data, **KEY).status_code, 410)
        self.assertEqual(post(SECTOR, dict(self.data, sweep_width=400), **KEY).status_code, 409)
        self.assertEqual(Search.objects.count(), 1)
        self.assertEqual(TimeLineEntry.objects.count(), events)

    def test_keys_are_optional_and_scoped_to_credentials(self):
        """A second token, another key and unkeyed posts can intentionally repeat work."""
        for _ in range(2):
            raw, _token = create_api_token(self.smm.user1, can_write=True)
            response = self.client.post(SECTOR, self.data, HTTP_AUTHORIZATION=f'Bearer {raw}', **KEY)
            self.assertEqual(response.status_code, 200)
        for headers in (KEY, {'HTTP_IDEMPOTENCY_KEY': 'second'}, {}, {}):
            self.assertEqual(self.smm.client1.post(SECTOR, self.data, **headers).status_code, 200)
        self.assertEqual(Search.objects.count(), 6)

    def test_retry_rechecks_token_permissions(self):
        """Removing read access prevents a token from replaying saved geometry."""
        raw, token = create_api_token(self.smm.user1, can_write=True)
        headers = dict(KEY, HTTP_AUTHORIZATION=f'Bearer {raw}')
        self.assertEqual(self.client.post(SECTOR, self.data, **headers).status_code, 200)
        token.can_read = False
        token.save(update_fields=['can_read'])
        self.assertEqual(self.client.post(SECTOR, self.data, **headers).status_code, 403)
        self.assertEqual(Search.objects.count(), 1)

    def test_invalid_key(self):
        """Invalid keys must not silently disable retry protection."""
        for key in ('', '  ', 'x' * 256):
            response = self.smm.client1.post(SECTOR, self.data, HTTP_IDEMPOTENCY_KEY=key)
            self.assertEqual(response.status_code, 400)
        self.assertFalse(Search.objects.exists())

    def test_failed_creation_releases_key(self):
        """A failure after saving the search must roll back the entire transaction."""
        with patch('search.views.to_geojson', side_effect=RuntimeError('serialization failed')):
            with self.assertRaises(RuntimeError):
                self.smm.client1.post(SECTOR, self.data, **KEY)
        self.assertFalse(SearchCreation.objects.exists())
        self.assertFalse(Search.objects.exists())
        self.assertEqual(self.smm.client1.post(SECTOR, self.data, **KEY).status_code, 200)


class ConcurrentSearchRetryTests(SearchRetryFixture, TransactionTestCase):
    """Use independent database connections to exercise competing requests."""

    def test_concurrent_retry(self):
        """Two requests with one key must both receive the same search."""
        barrier = Barrier(2, timeout=10)
        events = TimeLineEntry.objects.count()
        original_save = SearchCreation.save

        def synchronized_save(creation, *args, **kwargs):
            # Both get_or_create lookups must miss before either reservation can be inserted.
            if kwargs.get('force_insert'):
                barrier.wait()
            return original_save(creation, *args, **kwargs)

        def submit():
            try:
                client = Client()
                client.cookies = self.smm.client1.cookies.copy()
                return client.post(SECTOR, self.data, **KEY)
            finally:
                connections.close_all()

        with patch.object(SearchCreation, 'save', synchronized_save), ThreadPoolExecutor(max_workers=2) as pool:
            responses = [pool.submit(submit) for _ in range(2)]
            first, second = (future.result() for future in responses)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(Search.objects.count(), 1)
        self.assertEqual(TimeLineEntry.objects.count(), events + 1)
