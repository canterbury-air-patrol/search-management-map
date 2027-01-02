"""Malformed search parameters must be rejected before any search is generated."""

from django.contrib.gis.geos import LineString, Point, Polygon
from django.test import TestCase

from assets.tests import AssetsHelpers
from data.models import GeoTimeLabel
from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers

from .models import Search


class SearchInvalidInputTestCase(TestCase):
    """Preview and create share the same parameter checks."""

    def setUp(self):
        self.smm = SMMTestUsers()
        self.mission = MissionFunctions(self.smm).create_mission('input test').get_object()
        asset_type = AssetsHelpers(self.smm).create_asset_type().pk
        poi = {'poi_id': self.datum('poi', Point(172.5, -43.5)), 'asset_type_id': asset_type, 'sweep_width': 200}
        line = {'line_id': self.datum('line', LineString((172.5, -43.5), (172.6, -43.6))), 'asset_type_id': asset_type, 'sweep_width': 200}
        ring = ((172.5, -43.5), (172.52, -43.5), (172.52, -43.52), (172.5, -43.5))
        poly = {'poly_id': self.datum('polygon', Polygon(ring)), 'asset_type_id': asset_type, 'sweep_width': 200}
        self.routes = {
            '/search/sector/create/': poi,
            '/search/expandingbox/create/': {**poi, 'iterations': 2, 'first_bearing': 0},
            '/search/trackline/create/': line,
            '/search/shoreline/create/': line,
            '/search/creepingline/create/track/': {**line, 'width': 100},
            '/search/creepingline/create/polygon/': poly,
        }

    def datum(self, kind, geometry):
        """Create a datum in the test mission."""
        return GeoTimeLabel.objects.create(geo=geometry, geo_type=kind, label=kind, created_by=self.smm.user1, mission=self.mission).pk

    def check(self, url, changes, status, expected=None):
        """Previewing and creating with these changes both give this status and these properties."""
        data = {name: value for name, value in {**self.routes[url], **changes}.items() if value is not None}
        for method in (self.smm.client1.get, self.smm.client1.post):
            with self.subTest(url=url, method=method.__name__, changes=changes):
                response = method(url, data)
                self.assertEqual(response.status_code, status)
                if expected:
                    properties = response.json()['features'][0]['properties']
                    self.assertEqual({name: properties[name] for name in expected}, expected)

    def test_invalid_values(self):
        """Values that can't be used are rejected on every route."""
        for url, valid in self.routes.items():
            datum_id = next(iter(valid))
            for changes in (
                {'sweep_width': None}, {'sweep_width': ''}, {'sweep_width': 'wide'}, {'sweep_width': 'nan'},
                {'sweep_width': -1}, {'sweep_width': 3000000000}, {'asset_type_id': 'boat'}, {datum_id: 'here'},
            ):
                self.check(url, changes, 400)
        for changes in ({'iterations': None}, {'iterations': 0}, {'iterations': 'two'}, {'iterations': 101}, {'first_bearing': -1}, {'first_bearing': 361}, {'first_bearing': 'north'}, {'first_bearing': '45.5'}):
            self.check('/search/expandingbox/create/', changes, 400)
        for changes in ({'width': None}, {'width': ''}, {'width': -1}, {'width': 3000000000}):
            self.check('/search/creepingline/create/track/', changes, 400)
        self.assertEqual(Search.objects.count(), 0)

    def test_zero_sweep_width(self):
        """Generating a polygon search with no sweep width would never finish."""
        for url in self.routes:
            self.check(url, {'sweep_width': 0}, 400)

    def test_accepted_limits(self):
        """The largest accepted values can be generated, and fractions are truncated."""
        for url in self.routes:
            self.check(url, {'sweep_width': 100000}, 200)
            self.check(url, {'sweep_width': '200.9'}, 200, {'sweep_width': 200})
        self.check('/search/expandingbox/create/', {'sweep_width': 100000, 'iterations': 100}, 200)
        self.check('/search/creepingline/create/track/', {'width': 100000}, 200)
        self.check('/search/creepingline/create/track/', {'width': 0}, 200)
        self.check('/search/creepingline/create/track/', {'width': '100.9'}, 200, {'width': 100})

    def test_default_bearing(self):
        """The form sends a blank bearing when the user clears it."""
        for value in (None, ''):
            self.check('/search/expandingbox/create/', {'first_bearing': value}, 200, {'first_bearing': 0})

    def test_missing_objects(self):
        """Missing or unknown ids are still not found."""
        for url, valid in self.routes.items():
            for name in (next(iter(valid)), 'asset_type_id'):
                self.check(url, {name: None}, 404)
                self.check(url, {name: 0}, 404)
