"""
Tests and helper functions for token helpers.
"""

from types import SimpleNamespace

from django.test import SimpleTestCase

from .helpers import (
    check_token_scope,
    cross_mission_token_forbidden_response,
    get_api_token,
    request_has_invalid_token,
    token_allows_admin,
    token_allows_read,
    token_allows_write,
    token_forbidden_response,
)
from .models import (
    APIToken,
    SCOPE_ALL_ASSETS,
    SCOPE_ALL_MISSIONS,
    SCOPE_ALL_ORGANIZATIONS,
    SCOPE_ASSET,
    SCOPE_GLOBAL,
    SCOPE_MISSION,
    SCOPE_ORGANIZATION,
)


def create_api_token(owner, **kwargs):
    """
    Create a persisted API token and return its raw value with the model row.

    The model has no default scope; tests that do not care get a global token.
    """
    raw, prefix, key = APIToken.generate()
    kwargs.setdefault('scope_type', SCOPE_GLOBAL)
    token = APIToken.objects.create(
        key=key,
        prefix=prefix,
        name='test token',
        owner=owner,
        **kwargs,
    )
    return raw, token


def denied_mission_writers(users, mission, other_mission):
    """Pair credentials with expected failures for writes to an existing object."""
    reader, _ = create_api_token(users.user1, scope_type=SCOPE_MISSION, mission=mission)
    other, _ = create_api_token(users.user1, scope_type=SCOPE_MISSION, mission=other_mission, can_write=True)
    outsider, _ = create_api_token(users.user2, scope_type=SCOPE_MISSION, mission=mission, can_write=True)
    return (('read only', reader, 403), ('wrong mission', other, 403), ('nonmember', outsider, 404))


class TokenHelperTestCase(SimpleTestCase):
    # pylint: disable=too-many-public-methods
    """
    Tests for API token permission and scope helpers.
    """
    def request(self, token=None, invalid=False):
        """
        Return a small request-like object.
        """
        request = SimpleNamespace(api_token=token)
        if invalid:
            setattr(request, '_invalid_token', True)
        return request

    def token(self, scope_type=SCOPE_GLOBAL, **kwargs):
        """
        Return an unsaved token-like APIToken instance.
        """
        return APIToken(scope_type=scope_type, **kwargs)

    def resource(self, pk):
        """
        Return a small resource-like object.
        """
        return SimpleNamespace(pk=pk)

    def test_missing_token_allows_existing_session_checks(self):
        """
        Requests without API tokens defer to existing session auth decorators.
        """
        request = self.request()

        self.assertIsNone(get_api_token(request))
        self.assertTrue(token_allows_read(request))
        self.assertTrue(token_allows_write(request))
        self.assertTrue(token_allows_admin(request))
        self.assertTrue(check_token_scope(request, mission=self.resource(1)))

    def test_invalid_token_sentinel_is_detected(self):
        """
        Invalid-token requests are distinguishable from anonymous requests.
        """
        self.assertTrue(request_has_invalid_token(self.request(invalid=True)))

    def test_permission_flags_are_enforced_for_tokens(self):
        """
        Token read/write/admin checks use the token permission flags.
        """
        request = self.request(self.token(can_read=True, can_write=False, can_admin=False))

        self.assertTrue(token_allows_read(request))
        self.assertFalse(token_allows_write(request))
        self.assertFalse(token_allows_admin(request))

    def test_global_scope_allows_any_resource(self):
        """
        Global-scoped tokens can pass any resource scope check.
        """
        request = self.request(self.token(SCOPE_GLOBAL))

        self.assertTrue(check_token_scope(
            request,
            organization=self.resource(1),
            mission=self.resource(2),
            asset=self.resource(3),
        ))

    def test_mission_scope_requires_matching_mission(self):
        """
        Mission-scoped tokens are restricted to their mission.
        """
        request = self.request(self.token(SCOPE_MISSION, mission_id=4))

        self.assertTrue(check_token_scope(request, mission=self.resource(4)))
        self.assertFalse(check_token_scope(request, mission=self.resource(5)))

    def test_asset_scope_requires_matching_asset(self):
        """
        Asset-scoped tokens are restricted to their asset.
        """
        request = self.request(self.token(SCOPE_ASSET, asset_id=6))

        self.assertTrue(check_token_scope(request, asset=self.resource(6)))
        self.assertFalse(check_token_scope(request, asset=self.resource(7)))

    def test_organization_scope_requires_matching_organization(self):
        """
        Organization-scoped tokens are restricted to their organization.
        """
        request = self.request(self.token(SCOPE_ORGANIZATION, organization_id=8))

        self.assertTrue(check_token_scope(request, organization=self.resource(8)))
        self.assertFalse(check_token_scope(request, organization=self.resource(9)))

    def test_all_missions_requires_mission(self):
        """
        An organization alone cannot satisfy a mission scope.
        """
        request = self.request(self.token(SCOPE_ALL_MISSIONS, organization_id=10))

        self.assertFalse(check_token_scope(request, organization=self.resource(10)))
        self.assertFalse(check_token_scope(request, organization=self.resource(11)))

    def test_all_missions_scope_passes_without_organization_limit(self):
        """
        All-missions tokens without an org limit pass mission scope checks.
        """
        request = self.request(self.token(SCOPE_ALL_MISSIONS))

        self.assertTrue(check_token_scope(request, mission=self.resource(16)))
        self.assertTrue(check_token_scope(request, mission=self.resource(17)))

    def test_all_assets_scope_passes_asset_scope_checks(self):
        """
        All-assets tokens can pass asset scope checks.
        """
        request = self.request(self.token(SCOPE_ALL_ASSETS))

        self.assertTrue(check_token_scope(request, asset=self.resource(18)))

    def test_token_forbidden_response_rejects_scope_mismatch(self):
        """
        The response helper returns 403 when token scope does not match.
        """
        request = self.request(self.token(SCOPE_MISSION, mission_id=12))

        response = token_forbidden_response(request, mission=self.resource(13))

        self.assertEqual(response.status_code, 403)

    def test_token_forbidden_response_rejects_read_only_write(self):
        """
        The response helper returns 403 for read-only write attempts.
        """
        request = self.request(self.token(can_read=True, can_write=False))

        response = token_forbidden_response(request, write=True)

        self.assertEqual(response.status_code, 403)

    def test_token_forbidden_response_allows_matching_write_token(self):
        """
        The response helper returns None when scope and permission pass.
        """
        request = self.request(self.token(SCOPE_MISSION, mission_id=14, can_write=True))

        response = token_forbidden_response(request, mission=self.resource(14), write=True)

        self.assertIsNone(response)

    def test_scoped_tokens_require_resource_context(self):
        """
        A missing resource cannot establish permission for a scoped token.
        """
        for scope in (SCOPE_MISSION, SCOPE_ASSET, SCOPE_ORGANIZATION, SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS):
            with self.subTest(scope=scope):
                self.assertFalse(check_token_scope(self.request(self.token(scope))))

    def test_read_permission_required(self):
        """
        Write permission alone does not grant read access.
        """
        request = self.request(self.token(can_read=False, can_write=True))
        self.assertEqual(token_forbidden_response(request).status_code, 403)
        self.assertIsNone(token_forbidden_response(request, write=True))

    def test_cross_mission_guard_allows_session_requests(self):
        """
        Cross-mission aggregate checks defer to session auth without a token.
        """
        response = cross_mission_token_forbidden_response(self.request())

        self.assertIsNone(response)

    def test_cross_mission_guard_rejects_resource_scoped_token(self):
        """
        Mission-scoped tokens cannot read cross-mission aggregate endpoints.
        """
        response = cross_mission_token_forbidden_response(self.request(self.token(SCOPE_MISSION)))

        self.assertEqual(response.status_code, 403)

    def test_cross_mission_guard_rejects_token_without_read_permission(self):
        """
        Cross-mission aggregate endpoints require token read permission.
        """
        response = cross_mission_token_forbidden_response(self.request(self.token(
            SCOPE_ALL_MISSIONS,
            can_read=False,
        )))

        self.assertEqual(response.status_code, 403)

    def test_cross_mission_guard_allows_cross_mission_scopes(self):
        """
        Global, all-organization, and all-missions tokens can read aggregates.
        """
        scopes = (
            SCOPE_GLOBAL,
            SCOPE_ALL_ORGANIZATIONS,
            SCOPE_ALL_MISSIONS,
        )

        for scope in scopes:
            with self.subTest(scope=scope):
                response = cross_mission_token_forbidden_response(self.request(self.token(scope)))

                self.assertIsNone(response)
