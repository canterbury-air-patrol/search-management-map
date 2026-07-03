"""
Tests for token scope enforcement on Marine SAR aggregate endpoints.
"""
# pylint: disable=duplicate-code

from django.contrib.gis.geos import LineString, Point
from django.test import TestCase

from data.models import GeoTimeLabel
from marinesar.models import MarineTotalDriftVector
from mission.tests import MissionFunctions
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers

from .models import SCOPE_ALL_MISSIONS, SCOPE_MISSION
from .test_helpers import create_api_token


class TokenMarineSARScopeTestCase(TestCase):
    """
    Tests for token access to cross-mission Marine SAR endpoints.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.missions = MissionFunctions(self.smm)
        self.mission = self.missions.create_mission('token marine sar mission')
        orgs = OrganizationFunctions(self.smm)
        self.organization = orgs.create_organization('marine sar')
        self.mission.add_organization(self.organization)
        other = self.missions.create_mission('other mission')
        other.add_organization(orgs.create_organization('other organization'))
        self.vector = self.create_vector(self.mission.get_object())
        self.other_vector = self.create_vector(other.get_object())

    def create_vector(self, mission):
        """Create a current drift vector with a datum in the same mission."""
        datum = GeoTimeLabel.objects.create(
            geo=Point(172.5, -43.5), label='datum', geo_type='poi',
            mission=mission, created_by=self.smm.user1,
        )
        return MarineTotalDriftVector.objects.create(
            geo=LineString((172.5, -43.5), (172.51, -43.51)), datum=datum,
            leeway_multiplier=1.0, leeway_modifier=0.0,
            mission=mission, created_by=self.smm.user1,
        )

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def aggregate_urls(self):
        """
        Return cross-mission Marine SAR aggregate URLs.
        """
        return (
            '/mission/all/sar/marine/vectors/current/',
            '/mission/current/sar/marine/vectors/current/',
        )

    def test_mission_scoped_token_rejects_aggregate_marine_sar_reads(self):
        """
        Mission-scoped tokens cannot read Marine SAR data across missions.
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

    def test_all_missions_token_allows_aggregate_marine_sar_reads(self):
        """
        All-missions tokens can read all/current mission Marine SAR aggregates.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ALL_MISSIONS,
        )

        self.assert_vectors(raw, [self.vector, self.other_vector])

    def test_all_missions_token_restricted_to_organization(self):
        """Only vectors from missions linked to the token's organization are visible."""
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ALL_MISSIONS,
            organization_id=self.organization.org_id,
        )
        self.assert_vectors(raw, [self.vector])

    def assert_vectors(self, raw, expected):
        """Check the exact set of vectors returned by both aggregate endpoints."""
        for url in self.aggregate_urls():
            with self.subTest(url=url):
                response = self.client.get(url, **self.bearer(raw))
                self.assertEqual(response.status_code, 200)
                self.assertCountEqual(
                    [feature['properties']['pk'] for feature in response.json()['features']],
                    [str(vector.pk) for vector in expected],
                )
