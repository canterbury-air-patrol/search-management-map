"""
Tests for token authentication on KML endpoints.
"""

from datetime import timedelta

from django.test import Client, TestCase, override_settings
from django.utils import timezone

from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers

from .middleware import MAX_QUERY_STRING_TOKEN_LIFETIME
from .models import SCOPE_ALL_MISSIONS, SCOPE_GLOBAL, SCOPE_MISSION
from .test_helpers import create_api_token


class KMLTokenAuthTestCase(TestCase):
    """
    Tests for protected mission KML endpoints.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.missions = MissionFunctions(self.smm)
        self.mission = self.missions.create_mission('kml mission')
        self.other_mission = self.missions.create_mission('other kml mission')
        self.client = Client()

    def kml_paths(self, mission):
        """
        Return all mission KML endpoint paths.
        """
        mission_id = mission.mission_pk
        return [
            f'/mission/{mission_id}/search/notstarted/kml/',
            f'/mission/{mission_id}/search/inprogress/kml/',
            f'/mission/{mission_id}/search/completed/kml/',
            f'/mission/{mission_id}/data/pois/current/kml/',
            f'/mission/{mission_id}/data/userpolygons/current/kml/',
            f'/mission/{mission_id}/data/userlines/current/kml/',
        ]

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def mission_token(self, mission, **kwargs):
        """
        Return a read-only token scoped to the given mission.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=mission.get_object(),
            **kwargs,
        )
        return raw

    def query_token(self, mission, **kwargs):
        """
        Return a raw token that meets the query-string restrictions: a
        read-only mission token expiring well within the allowed lifetime.
        """
        kwargs.setdefault('expires', timezone.now() + timedelta(days=1))
        return self.mission_token(mission, **kwargs)

    def test_kml_endpoints_reject_anonymous_requests(self):
        """
        KML endpoints no longer expose mission data to anonymous callers.
        """
        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)

    def test_kml_endpoints_reject_invalid_tokens(self):
        """
        Invalid KML URL tokens return 401.
        """
        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path, HTTP_AUTHORIZATION='Bearer invalid')
                self.assertEqual(response.status_code, 401)

    def test_kml_endpoints_allow_matching_mission_token(self):
        """
        A read-only mission token can fetch its scoped KML URLs over a Bearer header.

        Header tokens aren't subject to the query-string restrictions, so a
        non-expiring token still works here.
        """
        raw = self.mission_token(self.mission)

        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path, **self.bearer(raw))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/vnd.google-earth.kml+xml')

    def test_kml_endpoints_allow_matching_mission_query_token(self):
        """
        KML endpoints accept short-lived, read-only, matching-mission query-string tokens.
        """
        raw = self.query_token(self.mission)

        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path, {'token': raw})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Content-Type'], 'application/vnd.google-earth.kml+xml')
                self.assertEqual(response['Cache-Control'], 'no-store')
                self.assertEqual(response['Referrer-Policy'], 'no-referrer')

    def test_kml_query_token_with_automatic_expiry(self):
        """The seven-day URL limit also applies when the server chooses expiry."""
        path = self.kml_paths(self.mission)[0]
        fields = {'name': 'feed', 'scope_type': SCOPE_MISSION, 'mission_id': self.mission.mission_pk}
        for default, maximum, status in ((7, None, 200), (None, 7, 200), (8, None, 403)):
            with self.subTest(default=default, maximum=maximum):
                with override_settings(TOKEN_DEFAULT_DAYS=default, TOKEN_MAX_DAYS=maximum):
                    issued = self.smm.client1.post('/tokens/', fields)
                self.assertEqual(issued.status_code, 201)
                response = self.client.get(path, {'token': issued.json()['token']})
                self.assertEqual(response.status_code, status)

    def test_kml_endpoints_reject_other_mission_token(self):
        """
        A token scoped to another mission cannot fetch these KML URLs.
        """
        raw = self.mission_token(self.other_mission)

        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path, **self.bearer(raw))
                self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_other_mission(self):
        """
        A query-string token scoped to another mission is rejected too.
        """
        raw = self.query_token(self.other_mission)

        for path in self.kml_paths(self.mission):
            with self.subTest(path=path):
                response = self.client.get(path, {'token': raw})
                self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_write_scope(self):
        """
        A write-capable token cannot be used from the query string.
        """
        raw = self.query_token(self.mission, can_write=True)
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_admin_scope(self):
        """
        An admin-capable token cannot be used from the query string.
        Admin permission requires write permission, so the token has both.
        """
        raw = self.query_token(self.mission, can_write=True, can_admin=True)
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_global_scope(self):
        """
        A global-scope token cannot be used from the query string.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_GLOBAL,
            expires=timezone.now() + timedelta(days=1),
        )
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_all_missions_scope(self):
        """
        An all_missions-scope token cannot be used from the query string.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ALL_MISSIONS,
            expires=timezone.now() + timedelta(days=1),
        )
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_non_expiring_token(self):
        """
        A query-string token with no expiry is rejected.
        """
        raw = self.mission_token(self.mission)
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_kml_query_token_rejects_excessively_long_lived_token(self):
        """
        A query-string token expiring beyond the maximum lifetime is rejected.
        """
        raw = self.query_token(
            self.mission,
            expires=timezone.now() + MAX_QUERY_STRING_TOKEN_LIFETIME + timedelta(days=1),
        )
        response = self.client.get(self.kml_paths(self.mission)[0], {'token': raw})
        self.assertEqual(response.status_code, 403)

    def test_query_token_requires_kml_route_and_read_method(self):
        """
        A valid URL credential may only be used for KML downloads.
        """
        raw = self.query_token(self.mission)
        path = f'/mission/{self.mission.mission_pk}/details/'
        self.assertEqual(self.client.get(path, {'token': raw}).status_code, 403)
        self.assertEqual(self.client.post(f'{self.kml_paths(self.mission)[0]}?token={raw}').status_code, 403)
