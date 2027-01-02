"""
Tests for marinesar functionality
"""

from datetime import time
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from django.contrib.gis.geos import Point, LineString

from data.models import GeoTimeLabel
from mission.models import Mission, MissionUser
from smm.tests import SMMTestUsers

from .models import MarineTotalDriftVector, MarineTotalDriftVectorCurrent, MarineTotalDriftVectorWind


class MarineVectorCreateTestCase(TestCase):
    """
    Tests for creating marine total drift vectors
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        # A mission the user is a member of, and a separate mission they are not
        self.mission = Mission.objects.create(creator=self.smm.user1, mission_name='marine mission')
        MissionUser(mission=self.mission, user=self.smm.user1, permissions_admin=True, creator=self.smm.user1).save()
        self.other_mission = Mission.objects.create(creator=self.smm.user2, mission_name='other mission')
        MissionUser(mission=self.other_mission, user=self.smm.user2, permissions_admin=True, creator=self.smm.user2).save()
        self.poi = self._make_poi(self.mission, self.smm.user1, 'datum')
        self.other_poi = self._make_poi(self.other_mission, self.smm.user2, 'other datum')

    @staticmethod
    def _make_poi(mission, user, label):
        return GeoTimeLabel.objects.create(geo=Point(172.5, -43.5), created_by=user, label=label, geo_type='poi', mission=mission)

    def _payload(self, poi):
        return {
            'poi_id': poi.pk,
            'from_lat': -43.5, 'from_lng': 172.5,
            'leeway_multiplier': 1.0, 'leeway_modifier': 0.0,
            'curr_total': 1, 'wind_total': 0,
            'curr_0_from': '12:00', 'curr_0_to': '13:00',
            'curr_0_direction': 90, 'curr_0_distance': 1.0, 'curr_0_speed': 1.0,
        }

    def _url(self):
        return f'/mission/{self.mission.pk}/sar/marine/vectors/create/'

    def test_create_with_same_mission_datum(self):
        """A datum from the current mission is accepted and the vector is saved."""
        response = self.smm.client1.post(self._url(), self._payload(self.poi))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MarineTotalDriftVector.objects.filter(mission=self.mission).count(), 1)

    def test_create_rejects_cross_mission_datum(self):
        """A datum from another mission is rejected and no vector is saved."""
        response = self.smm.client1.post(self._url(), self._payload(self.other_poi))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(MarineTotalDriftVector.objects.count(), 0)

    def test_preview_rejects_cross_mission_datum(self):
        """The GET preview path also rejects a cross-mission datum."""
        response = self.smm.client1.get(self._url(), self._payload(self.other_poi))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(MarineTotalDriftVector.objects.count(), 0)

    def test_invalid_input(self):
        """Missing and malformed values are rejected by preview and create."""
        valid = {
            **self._payload(self.poi),
            'wind_total': 1, 'wind_0_from': '1200', 'wind_0_to': '1300', 'wind_0_from_direction': 270,
            'wind_0_direction': 90, 'wind_0_distance': 1.0, 'wind_0_speed': 1.0,
        }
        cases = [{name: bad} for name in valid for bad in (None, 'bad') if (name, bad) != ('poi_id', None)]
        cases += [
            {'from_lat': 91}, {'leeway_multiplier': 'nan'}, {'leeway_modifier': -1}, {'curr_total': -1}, {'curr_total': 2},
            {'curr_total': 0, 'wind_total': 0}, {'curr_0_from': '25:00'}, {'wind_0_to': '1299'}, {'curr_0_direction': 361},
            {'curr_0_distance': 20000}, {'curr_0_distance': -1}, {'wind_0_distance': -1}, {'wind_0_speed': -1},
            {'curr_0_from': '12345'}, {'curr_0_from': '120000'}, {'curr_0_from': '930'},
        ]
        for changes in cases:
            data = {name: value for name, value in {**valid, **changes}.items() if value is not None}
            for method in (self.smm.client1.get, self.smm.client1.post):
                with self.subTest(method=method.__name__, changes=changes):
                    self.assertEqual(method(self._url(), data).status_code, 400)
        self.assertEqual(MarineTotalDriftVector.objects.count(), 0)
        # Without any changes it is accepted, including times without a colon
        response = self.smm.client1.post(self._url(), valid)
        self.assertEqual(response.status_code, 200)
        wind = MarineTotalDriftVectorWind.objects.get()
        self.assertEqual((wind.start_time, wind.end_time), (time(12), time(13)))

    def test_failed_save_leaves_nothing(self):
        """The vector isn't kept when one of its parts can't be saved."""
        with patch.object(MarineTotalDriftVectorCurrent, 'save', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.smm.client1.post(self._url(), self._payload(self.poi))
        self.assertEqual(MarineTotalDriftVector.objects.count(), 0)

    def test_north_as_360(self):
        """A direction of 360 is stored as 0."""
        data = {
            **self._payload(self.poi), 'curr_0_direction': 360,
            'wind_total': 1, 'wind_0_from': '12:00:00', 'wind_0_to': '13:00:00', 'wind_0_from_direction': 360,
            'wind_0_direction': 180, 'wind_0_distance': 1.0, 'wind_0_speed': 1.0,
        }
        self.assertEqual(self.smm.client1.post(self._url(), data).status_code, 200)
        self.assertEqual(MarineTotalDriftVectorCurrent.objects.get().direction, 0)
        self.assertEqual(MarineTotalDriftVectorWind.objects.get().wind_from_direction, 0)


class MarineVectorClosedMissionTestCase(TestCase):
    """
    Marine vector create/preview/delete must be blocked on a closed mission.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.mission = Mission.objects.create(creator=self.smm.user1, mission_name='closed', closed=timezone.now(), closed_by=self.smm.user1)
        MissionUser(mission=self.mission, user=self.smm.user1, permissions_admin=True, creator=self.smm.user1).save()
        self.poi = GeoTimeLabel.objects.create(geo=Point(172.5, -43.5), created_by=self.smm.user1, label='datum', geo_type='poi', mission=self.mission)

    def _create_url(self):
        return f'/mission/{self.mission.pk}/sar/marine/vectors/create/'

    def test_create_rejected_on_closed_mission(self):
        """Saving a marine vector in a closed mission is forbidden."""
        response = self.smm.client1.post(self._create_url(), {'poi_id': self.poi.pk})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(MarineTotalDriftVector.objects.count(), 0)

    def test_preview_rejected_on_closed_mission(self):
        """Previewing a marine vector in a closed mission is forbidden."""
        response = self.smm.client1.get(self._create_url(), {'poi_id': self.poi.pk})
        self.assertEqual(response.status_code, 403)

    def test_delete_rejected_on_closed_mission(self):
        """Deleting a marine vector in a closed mission is forbidden."""
        vector = MarineTotalDriftVector.objects.create(
            geo=LineString((172.5, -43.5), (172.6, -43.6)), datum=self.poi,
            leeway_multiplier=1.0, leeway_modifier=0.0, mission=self.mission, created_by=self.smm.user1,
        )
        response = self.smm.client1.delete(f'/sar/marine/vectors/{vector.pk}/')
        self.assertEqual(response.status_code, 403)
        vector.refresh_from_db()
        self.assertIsNone(vector.deleted_at)
