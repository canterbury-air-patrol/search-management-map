"""
Tests for data view helpers
"""

from xml.etree import ElementTree

from django.contrib.gis.geos import Point
from django.test import TestCase, RequestFactory
from django.http import HttpResponse

from mission.models import Mission
from smm.tests import SMMTestUsers

from .view_helpers import to_geojson, to_kml, geotimelabel_replace, point_label_make, user_polygon_make, user_line_make
from .models import GeoTimeLabel


class ViewHelpersTestCase(TestCase):
    """Tests for the data view helper functions."""

    def setUp(self):
        self.smm = SMMTestUsers()
        self.factory = RequestFactory()
        # create a mission for objects
        self.mission = Mission.objects.create(mission_name='m', creator=self.smm.user1)

    def test_to_geojson_and_kml(self):
        """to_geojson and to_kml return correct content types and include label data."""
        # create a simple GeoTimeLabel
        ptl = GeoTimeLabel.objects.create(geo=Point(174.0, -41.0), label='here', created_by=self.smm.user1, mission=self.mission, geo_type='poi')

        # geojson
        resp = to_geojson(GeoTimeLabel, [ptl])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Content-Type'], 'application/geo+json')
        self.assertIn('here', resp.content.decode('utf-8'))

        # kml
        resp2 = to_kml(GeoTimeLabel, [ptl])
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2['Content-Type'], 'application/vnd.google-earth.kml+xml')
        self.assertIn('<kml', resp2.content.decode('utf-8'))

    def test_to_kml_escapes_user_content(self):
        """A label with CDATA/markup characters round-trips to well-formed KML."""
        evil_label = 'pwn]]><script>alert(1)</script> & <b>x</b>'
        ptl = GeoTimeLabel.objects.create(geo=Point(174.0, -41.0), label=evil_label, created_by=self.smm.user1, mission=self.mission, geo_type='poi')

        resp = to_kml(GeoTimeLabel, [ptl])
        content = resp.content.decode('utf-8')

        # The raw markup must not appear unescaped (no CDATA breakout / tag injection)
        self.assertNotIn('<script>', content)
        self.assertNotIn(']]>', content)

        # The document must be well-formed and the label must round-trip exactly
        root = ElementTree.fromstring(content)
        ns = {'kml': 'http://www.opengis.net/kml/2.2'}
        name = root.find('.//kml:Placemark/kml:name', ns)
        description = root.find('.//kml:Placemark/kml:description', ns)
        self.assertEqual(name.text, str(ptl))
        self.assertEqual(description.text, str(ptl))

    def test_geotimelabel_replace_checks(self):
        """geotimelabel_replace returns 404 for deleted or replaced objects."""
        # make an object and mark deleted
        ptl = GeoTimeLabel.objects.create(geo=Point(174.0, -41.0), label='x', created_by=self.smm.user1, mission=self.mission, geo_type='poi')
        ptl.deleted_at = ptl.created_at
        ptl.deleted_by = self.smm.user1
        ptl.save()

        resp = geotimelabel_replace(None, 'POI', ptl, self.mission, lambda r, mission=None, replaces=None: None)
        self.assertEqual(resp.status_code, 404)

        # now mark replaced
        ptl2 = GeoTimeLabel.objects.create(geo=Point(174.1, -41.1), label='y', created_by=self.smm.user1, mission=self.mission, geo_type='poi')
        ptl2.replaced_by = ptl
        ptl2.save()
        resp2 = geotimelabel_replace(None, 'POI', ptl2, self.mission, lambda r, mission=None, replaces=None: None)
        self.assertEqual(resp2.status_code, 404)

    def test_point_label_make_missing_and_create(self):
        """point_label_make returns 400 on missing params and 200 on valid POST."""
        # missing params should return bad request
        req = self.factory.get('/')
        req.user = self.smm.user1
        resp = point_label_make(req, mission=self.mission)
        self.assertEqual(resp.status_code, 400)

        # valid post should create and return geojson
        req2 = self.factory.post('/', data={'lat': '-41.0', 'lon': '174.0', 'label': 'created'})
        req2.user = self.smm.user1
        resp2 = point_label_make(req2, mission=self.mission)
        self.assertEqual(resp2.status_code, 200)
        self.assertIn('created', resp2.content.decode('utf-8'))

    def test_user_polygon_and_line_make(self):  # pylint: disable=too-many-locals
        """user_polygon_make and user_line_make handle creation and replace failure.

        Method rejection is enforced by @require_POST on the views (see the
        userlines/userpolygons create tests in test_udl.py).
        """
        # valid polygon create
        data = {
            'label': 'poly',
            'points': '3',
            'point0_lat': '-41.0', 'point0_lng': '174.0',
            'point1_lat': '-41.1', 'point1_lng': '174.1',
            'point2_lat': '-41.2', 'point2_lng': '174.2',
        }
        req2 = self.factory.post('/', data=data)
        req2.user = self.smm.user1
        resp2 = user_polygon_make(req2, mission=self.mission)
        self.assertEqual(resp2.status_code, 200)
        self.assertIn('poly', resp2.content.decode('utf-8'))

        # replace failure should delete and return bad request
        class Dummy:  # pylint: disable=too-few-public-methods
            """Stub replaceable object whose replace() always fails."""

            def replace(self, _obj):
                """Always report replacement failure."""
                return False

        req3 = self.factory.post('/', data=data)
        req3.user = self.smm.user1
        resp3 = user_polygon_make(req3, mission=self.mission, replaces=Dummy())
        self.assertEqual(resp3.status_code, 400)

        # valid line create
        data_line = {
            'label': 'line',
            'points': '2',
            'point0_lat': '-41.0', 'point0_lng': '174.0',
            'point1_lat': '-41.1', 'point1_lng': '174.1',
        }
        reql = self.factory.post('/', data=data_line)
        reql.user = self.smm.user1
        resp_l = user_line_make(reql, mission=self.mission)
        self.assertEqual(resp_l.status_code, 200)
        self.assertIn('line', resp_l.content.decode('utf-8'))

        # replace failure for line
        reql2 = self.factory.post('/', data=data_line)
        reql2.user = self.smm.user1
        resp_l2 = user_line_make(reql2, mission=self.mission, replaces=Dummy())
        self.assertEqual(resp_l2.status_code, 400)

    def test_invalid_geometry_input(self):
        """Missing or malformed values are rejected without saving anything."""
        point = {'label': 'x', 'lat': '-41.0', 'lon': '174.0'}
        line = {
            'label': 'x', 'points': '2',
            'point0_lat': '-41.0', 'point0_lng': '174.0',
            'point1_lat': '-41.1', 'point1_lng': '174.1',
        }
        polygon = dict(line, points='3', point2_lat='-41.2', point2_lng='174.0')
        cases = [(point_label_make, point, changes) for changes in (
            {'label': None}, {'lat': None}, {'lat': ''}, {'lat': 'north'}, {'lat': 'nan'}, {'lat': '91'}, {'lon': 'inf'},
        )]
        for func, valid, too_few in ((user_line_make, line, '1'), (user_polygon_make, polygon, '2')):
            cases.extend((func, valid, changes) for changes in (
                {'label': None}, {'points': None}, {'points': 'many'}, {'points': '-1'}, {'points': too_few},
                {'points': '1000000000'}, {'point1_lat': None}, {'point1_lng': 'east'},
            ))
        for func, valid, changes in cases:
            with self.subTest(func=func.__name__, changes=changes):
                data = {name: value for name, value in {**valid, **changes}.items() if value is not None}
                request = self.factory.post('/', data=data)
                request.user = self.smm.user1
                self.assertEqual(func(request, mission=self.mission).status_code, 400)
        self.assertEqual(GeoTimeLabel.objects.count(), 0)

    def test_invalid_input_message(self):
        """The response says which value is wrong, without repeating it."""
        request = self.factory.post('/', data={'label': 'x', 'lat': '<b>north</b>', 'lon': '174.0'})
        request.user = self.smm.user1
        response = point_label_make(request, mission=self.mission)
        self.assertEqual(response.content.decode('utf-8'), 'lat must be a number')
        self.assertEqual(response['Content-Type'], 'text/plain')

    def test_point_across_antimeridian(self):
        """The map can produce longitudes past 180 when scrolled."""
        request = self.factory.post('/', data={'label': 'x', 'lat': '-41.0', 'lon': '181.0'})
        request.user = self.smm.user1
        self.assertEqual(point_label_make(request, mission=self.mission).status_code, 200)

    def test_geotimelabel_replace_success(self):
        """geotimelabel_replace calls the provided function when the object is live."""
        ptl = GeoTimeLabel.objects.create(geo=Point(174.2, -41.2), label='ok', created_by=self.smm.user1, mission=self.mission, geo_type='poi')

        def myfunc(_r, mission=None, replaces=None):  # pylint: disable=unused-argument
            return HttpResponse('ok')
        req = self.factory.get('/')
        req.user = self.smm.user1
        resp = geotimelabel_replace(req, 'POI', ptl, self.mission, myfunc)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('ok', resp.content.decode('utf-8'))

    def test_point_label_make_replace_failure(self):
        """point_label_make returns 400 and cleans up when replace() fails."""
        # replace failure should delete created point and return 400
        class DummyReplace:  # pylint: disable=too-few-public-methods
            """Stub replaceable object whose replace() always fails."""

            def replace(self, _obj):
                """Always report replacement failure."""
                return False
        req = self.factory.post('/', data={'lat': '-41.3', 'lon': '174.3', 'label': 'pt'})
        req.user = self.smm.user1
        resp = point_label_make(req, mission=self.mission, replaces=DummyReplace())
        self.assertEqual(resp.status_code, 400)
