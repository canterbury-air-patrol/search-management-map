"""
Integration tests for token-authenticated protected views.
"""

from django.test import Client, TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from organization.tests import OrganizationFunctions
from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers
from timeline.models import TimeLineEntry

from .models import SCOPE_ALL_MISSIONS, SCOPE_MISSION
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

    def test_invalid_expired_and_revoked_tokens_return_401(self):
        """
        All token sources reject unusable credentials even with a valid session.
        """
        owner = self.smm.user1
        expired, _ = create_api_token(owner, expires=timezone.now())
        revoked, _ = create_api_token(owner, revoked=True)
        path = f'/mission/{self.mission.mission_pk}/details/'
        client = Client(HTTP_ACCEPT='application/json')

        for logged_in in (False, True):
            if logged_in:
                client.force_login(owner)
                self.assertEqual(client.get(path).status_code, 200)

            for state, raw in (('invalid', 'invalid'), ('expired', expired), ('revoked', revoked)):
                sources = {
                    'bearer': self.bearer(raw),
                    'api_key': {'HTTP_X_API_KEY': raw},
                    'query': {'data': {'token': raw}},
                }
                for source, kwargs in sources.items():
                    with self.subTest(logged_in=logged_in, state=state, source=source):
                        self.assertEqual(client.get(path, **kwargs).status_code, 401)

    def test_organization_limited_missions(self):
        """
        The mission must belong to the organization specified by the token.
        """
        organization = OrganizationFunctions(self.smm).create_organization()
        self.mission.add_organization(organization)
        raw, _ = create_api_token(
            self.smm.user1, scope_type=SCOPE_ALL_MISSIONS, organization_id=organization.org_id,
        )
        for mission, status in ((self.mission, 200), (self.other_mission, 403)):
            with self.subTest(mission=mission.mission_pk):
                response = self.client.get(
                    f'/mission/{mission.mission_pk}/details/', HTTP_ACCEPT='application/json', **self.bearer(raw),
                )
                self.assertEqual(response.status_code, status)

    def test_asset_management_requires_admin_token(self):
        """
        An organization admin must also grant the token admin permission.
        """
        organization = OrganizationFunctions(self.smm).create_organization()
        asset = AssetsHelpers(self.smm).create_asset()
        path = f'/organization/{organization.org_id}/assets/{asset.pk}/'
        writer, _ = create_api_token(self.smm.user1, can_write=True)
        admin, _ = create_api_token(self.smm.user1, can_write=True, can_admin=True)
        for method in (self.client.post, self.client.delete):
            with self.subTest(method=method.__name__):
                self.assertEqual(method(path, **self.bearer(writer)).status_code, 403)
                self.assertEqual(method(path, **self.bearer(admin)).status_code, 200)
