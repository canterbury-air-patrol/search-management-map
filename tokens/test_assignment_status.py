"""Regression tests for mission assignment status authorization and writes."""

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from django.db import OperationalError, connections, transaction
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone

from assets.tests import AssetsHelpers
from mission.models import MissionAsset, MissionAssetStatus, MissionAssetStatusValue, MissionOrganization
from mission.tests import MissionFunctions
from organization.models import OrganizationAsset
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers
from timeline.helpers import timeline_record_mission_asset_status
from timeline.models import TimeLineEntry

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS, SCOPE_ALL_ORGANIZATIONS, SCOPE_ASSET, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token


class AssignmentStatusTests(TestCase):
    """Check resource scope independently of the owner's mission and asset access."""

    @classmethod
    def setUpTestData(cls):
        cls.users = SMMTestUsers()
        cls.mission = MissionFunctions(cls.users).create_mission('Status')
        cls.asset = AssetsHelpers(cls.users).create_asset()
        cls.assignment = MissionAsset.objects.create(
            mission=cls.mission.get_object(), asset=cls.asset, creator=cls.users.user1,
        )
        cls.value = MissionAssetStatusValue.objects.create(name='Searching')
        cls.path = f'/mission/{cls.mission.mission_pk}/assets/{cls.asset.pk}/status/'

    def headers(self, scope, write=True, **resources):
        """Create credentials for the mission member who owns the asset."""
        raw, _ = create_api_token(self.users.user1, scope_type=scope, can_write=write, **resources)
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}', 'HTTP_ACCEPT': 'application/json'}

    def check_write(self, headers, expected):
        """Only successful requests may add a status and its timeline entry."""
        statuses = MissionAssetStatus.objects.filter(mission_asset=self.assignment)
        entries = TimeLineEntry.objects.filter(mission=self.assignment.mission, event_type='mas')
        before = statuses.count(), entries.count()
        response = self.client.post(self.path, {'value_id': self.value.pk}, **headers)
        self.assertEqual(response.status_code, expected)
        increment = int(expected == 200)
        self.assertEqual((statuses.count(), entries.count()), tuple(count + increment for count in before))

    def test_wrong_scope_cannot_distinguish_active_from_removed(self):
        """Neither read nor write should disclose the existence of an assignment."""
        other = MissionFunctions(self.users).create_mission('Other')
        credentials = (
            self.headers(SCOPE_MISSION, mission=other.get_object()),
            self.headers(SCOPE_ASSET, asset=AssetsHelpers(self.users).create_asset(name='Other')),
        )
        for removed in (None, timezone.now()):
            self.assignment.removed = removed
            self.assignment.save(update_fields=['removed'])
            for headers in credentials:
                self.assertEqual(self.client.get(self.path, **headers).status_code, 403)
                self.check_write(headers, 403)

    def test_matching_read_only_tokens(self):
        """A read-only token can retrieve status but cannot change it."""
        MissionAssetStatus.objects.create(mission_asset=self.assignment, status=self.value)
        for headers in (self.headers(SCOPE_MISSION, False, mission=self.assignment.mission),
                        self.headers(SCOPE_ASSET, False, asset=self.asset)):
            self.assertEqual(self.client.get(self.path, **headers).status_code, 200)
            self.check_write(headers, 403)

    def test_assignment_removal_ends_access_for_existing_token(self):
        """A device must lose both read and write access on removal."""
        headers = self.headers(SCOPE_ASSET, asset=self.asset)
        self.check_write(headers, 200)
        self.assertEqual(self.client.get(self.path, **headers).status_code, 200)
        self.assignment.removed = timezone.now()
        self.assignment.save(update_fields=['removed'])
        self.assertEqual(self.client.get(self.path, **headers).status_code, 404)
        self.check_write(headers, 404)

    def test_organization_links(self):
        """Organization writes require asset links, collection qualifiers follow their resource."""
        org = OrganizationFunctions(self.users).create_organization('Status org')
        self.mission.add_organization(org)
        all_orgs = self.headers(SCOPE_ALL_ORGANIZATIONS)
        one_org = self.headers(SCOPE_ORGANIZATION, organization_id=org.org_id)
        assets = self.headers(SCOPE_ALL_ASSETS, organization_id=org.org_id)
        missions = self.headers(SCOPE_ALL_MISSIONS, organization_id=org.org_id)
        for headers in (all_orgs, one_org, assets):
            self.check_write(headers, 403)
        self.check_write(missions, 200)
        org.add_asset(self.asset)
        for headers in (all_orgs, one_org, assets):
            self.check_write(headers, 200)
        OrganizationAsset.objects.filter(asset=self.asset).update(removed=timezone.now())
        for headers in (all_orgs, one_org, assets):
            self.check_write(headers, 403)
        MissionOrganization.objects.filter(mission=self.assignment.mission).update(removed=timezone.now())
        self.check_write(missions, 403)

    def test_timeline_failure_rolls_back_status(self):
        """A failed timeline insert must leave no partial update."""
        headers = self.headers(SCOPE_ASSET, asset=self.asset)
        with patch('mission.views.timeline_record_mission_asset_status', side_effect=RuntimeError('timeline failed')):
            with self.assertRaisesRegex(RuntimeError, 'timeline failed'):
                self.client.post(self.path, {'value_id': self.value.pk}, **headers)
        self.assertFalse(MissionAssetStatus.objects.filter(mission_asset=self.assignment).exists())


class AssignmentLockTests(TransactionTestCase):
    """Use a separate transaction to verify that removal must wait for the status write."""

    @skipUnlessDBFeature('has_select_for_update_nowait')
    def test_assignment_locked_until_timeline_write(self):
        """A concurrent writer cannot acquire the assignment during the timeline insert."""
        users = SMMTestUsers()
        mission = MissionFunctions(users).create_mission('Status').get_object()
        asset = AssetsHelpers(users).create_asset()
        assignment = MissionAsset.objects.create(mission=mission, asset=asset, creator=users.user1)
        value = MissionAssetStatusValue.objects.create(name='Searching')

        def lock_assignment():
            try:
                with transaction.atomic():
                    MissionAsset.objects.select_for_update(nowait=True).get(pk=assignment.pk)
            finally:
                connections.close_all()

        def record(*args, **kwargs):
            with ThreadPoolExecutor(max_workers=1) as pool:
                with self.assertRaises(OperationalError) as error:
                    pool.submit(lock_assignment).result(timeout=10)
                self.assertEqual(error.exception.__cause__.sqlstate, '55P03')
            timeline_record_mission_asset_status(*args, **kwargs)

        path = f'/mission/{mission.pk}/assets/{asset.pk}/status/'
        with patch('mission.views.timeline_record_mission_asset_status', side_effect=record) as timeline:
            response = users.client1.post(path, {'value_id': value.pk})
        self.assertEqual(response.status_code, 200)
        timeline.assert_called_once()
