"""
Tests for API token scope enforcement on mission permission-mutation views.
"""

from organization.tests import OrganizationFunctions

from tokens.models import SCOPE_MISSION
from tokens.test_helpers import create_api_token

from .tests import MissionBaseTestCase


def bearer(raw):
    """
    Return Authorization header kwargs for the raw token.
    """
    return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}


class MissionAdminTokenScopeTestCase(MissionBaseTestCase):
    """
    A write-scoped token must not be usable to mutate mission admin state,
    even when its owner is a mission admin.
    """
    def setUp(self):
        super().setUp()
        self.orgs = OrganizationFunctions(self.smm)
        self.mission_wrapper = self.missions.create_mission('token_admin_scope')
        self.mission_wrapper.add_user(client=self.smm.client1, user=self.smm.user2)
        self.mission = self.mission_wrapper.get_object()

    def mission_scoped_token(self, owner, **kwargs):
        """
        Return a raw mission-scoped token for owner, restricted to self.mission.
        """
        raw, _token = create_api_token(
            owner,
            scope_type=SCOPE_MISSION,
            mission=self.mission,
            **kwargs,
        )
        return raw

    def user_permission_url(self, user):
        """
        Return the mission-user permission-mutation URL.
        """
        return f'/mission/{self.mission.pk}/users/{user.pk}/'

    def organization_permission_url(self, organization):
        """
        Return the mission-organization permission-mutation URL.
        """
        return f'/mission/{self.mission.pk}/organizations/{organization.org_id}/'

    def test_write_only_token_cannot_promote_user_to_admin(self):
        """
        A can_write=True, can_admin=False token owned by a mission admin
        cannot grant another user admin status.
        """
        raw = self.mission_scoped_token(self.smm.user1, can_write=True, can_admin=False)
        response = self.client.patch(
            self.user_permission_url(self.smm.user2),
            data='{"admin": true}',
            content_type='application/json',
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_scoped_token_owned_by_admin_can_promote_user(self):
        """
        A correctly scoped admin token owned by a mission admin succeeds.
        """
        raw = self.mission_scoped_token(self.smm.user1, can_write=True, can_admin=True)
        response = self.client.patch(
            self.user_permission_url(self.smm.user2),
            data='{"admin": true}',
            content_type='application/json',
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 200)

    def test_admin_scoped_token_owned_by_non_admin_is_rejected(self):
        """
        An admin-scoped token is still bound by the owner's own permissions.
        """
        raw = self.mission_scoped_token(self.smm.user2, can_write=True, can_admin=True)
        response = self.client.patch(
            self.user_permission_url(self.smm.user1),
            data='{"admin": true}',
            content_type='application/json',
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_token_scoped_to_another_mission_is_rejected(self):
        """
        An admin token scoped to a different mission cannot be used here.
        """
        other_mission = self.missions.create_mission('token_admin_scope_other').get_object()
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_MISSION,
            mission=other_mission,
            can_write=True,
            can_admin=True,
        )
        response = self.client.patch(
            self.user_permission_url(self.smm.user2),
            data='{"admin": true}',
            content_type='application/json',
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 403)

    def test_write_only_token_cannot_change_organization_permissions(self):
        """
        A write-only token cannot change mission-organization permissions.
        """
        organization = self.orgs.create_organization('token scope org')
        self.mission_wrapper.add_organization(organization)

        raw = self.mission_scoped_token(self.smm.user1, can_write=True, can_admin=False)
        response = self.client.post(
            self.organization_permission_url(organization),
            data={'add_user': 'true'},
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 403)

    def test_admin_scoped_token_can_change_organization_permissions(self):
        """
        A correctly admin-scoped token owned by a mission admin succeeds.
        """
        organization = self.orgs.create_organization('token scope org 2')
        self.mission_wrapper.add_organization(organization)

        raw = self.mission_scoped_token(self.smm.user1, can_write=True, can_admin=True)
        response = self.client.post(
            self.organization_permission_url(organization),
            data={'add_user': 'true'},
            **bearer(raw),
        )
        self.assertEqual(response.status_code, 302)
