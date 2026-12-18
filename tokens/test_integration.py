"""
Integration tests for token-authenticated protected views.
"""

from django.test import Client, TestCase
from django.utils import timezone

from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers
from timeline.models import TimeLineEntry

from .models import SCOPE_MISSION
from .test_helpers import create_api_token


class TokenProtectedViewTestCase(TestCase):
    """
    Tests for token scope and permission checks in protected views.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.missions = MissionFunctions(self.smm)
        self.mission = self.missions.create_mission('token mission')
        self.other_mission = self.missions.create_mission('other token mission')
        self.client = Client()

    def bearer(self, raw):
        """
        Return Authorization header kwargs for the raw token.
        """
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def test_mission_scoped_token_reads_matching_mission(self):
        """
        A mission-scoped token can read the mission it is scoped to.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
        )

        response = self.client.get(
            f'/mission/{self.mission.mission_pk}/details/',
            HTTP_ACCEPT='application/json',
            **self.bearer(raw),
        )

        self.assertEqual(response.status_code, 200)

    def test_mission_scoped_token_rejects_other_mission(self):
        """
        A mission-scoped token cannot read another mission the owner belongs to.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
        )

        response = self.client.get(
            f'/mission/{self.other_mission.mission_pk}/details/',
            HTTP_ACCEPT='application/json',
            **self.bearer(raw),
        )

        self.assertEqual(response.status_code, 403)

    def test_read_only_token_rejects_mission_write(self):
        """
        A read-only mission token cannot create timeline entries.
        """
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=self.mission.get_object(),
            can_write=False,
        )
        timeline_count = TimeLineEntry.objects.count()

        response = self.client.post(
            f'/mission/{self.mission.mission_pk}/timeline/',
            data={
                'message': 'token write should fail',
                'timestamp': timezone.now().isoformat(),
            },
            **self.bearer(raw),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(TimeLineEntry.objects.count(), timeline_count)
