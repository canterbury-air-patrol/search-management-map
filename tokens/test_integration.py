"""
Integration tests for token-authenticated protected views.
"""

from django.test import Client, TestCase
from django.utils import timezone

from assets.models import AssetStatusValue
from assets.tests import AssetsHelpers
from data.models import AssetPointTime
from organization.tests import OrganizationFunctions
from mission.models import MissionAsset, MissionAssetStatus, MissionAssetStatusValue, MissionOrganization
from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers
from timeline.models import TimeLineEntry

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS, SCOPE_ASSET, SCOPE_GLOBAL, SCOPE_MISSION
from .test_helpers import create_api_token


class TokenProtectedViewTestCase(TestCase):
    # pylint: disable=too-many-public-methods
    """
    Tests for token scope and permission checks in protected views.
    """
    def setUp(self):
        self.smm = SMMTestUsers()
        self.assets = AssetsHelpers(self.smm)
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

    def test_valid_global_token_reads_asset_list(self):
        """
        A valid global token can read a protected non-mission endpoint.
        """
        raw, _token = create_api_token(self.smm.user1, scope_type=SCOPE_GLOBAL)

        response = self.client.get('/assets/', **self.bearer(raw))

        self.assertEqual(response.status_code, 200)

    def test_invalid_token_returns_401_on_session_only_admin_view(self):
        """
        Middleware rejects invalid credentials before checking whether admin accepts tokens.
        """
        response = self.client.get('/admin/', **self.bearer('garbage'))

        self.assertEqual(response.status_code, 401)

    def test_all_assets_token_reads_owned_asset(self):
        """
        An all-assets token grants access to the user's own asset details.
        """
        assets = AssetsHelpers(self.smm)
        asset = assets.create_asset(owner=self.smm.user1)
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ALL_ASSETS)

        assets.check_asset_details(self, asset, client=Client(**self.bearer(raw)))

    def test_session_auth_still_reads_asset_list(self):
        """
        The asset API returns the session user's assets without an API token.
        """
        assets = AssetsHelpers(self.smm)
        asset = assets.create_asset()

        response = assets.get_my_asset_list(client=self.smm.client1)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.json()['assets']], [asset.pk])

    def test_mission_scoped_token_rejects_other_mission(self):
        """
        A mission-scoped token cannot read another mission the owner belongs to.
        """
        raw, token = create_api_token(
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
        token.refresh_from_db()
        self.assertIsNotNone(token.last_used)

    def test_read_only_token_rejects_mission_write(self):
        """
        A read-only mission token cannot create timeline entries.
        """
        raw, token = create_api_token(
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
        token.refresh_from_db()
        self.assertIsNone(token.last_used)
        self.assertEqual(TimeLineEntry.objects.count(), timeline_count)

    def test_asset_scoped_token_rejects_mission_write(self):
        """
        Asset-scoped tokens cannot pass mission-only write checks.
        """
        asset = AssetsHelpers(self.smm).create_asset(owner=self.smm.user1)
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ASSET,
            asset=asset,
            can_write=True,
        )
        timeline_count = TimeLineEntry.objects.count()

        response = self.client.post(
            f'/mission/{self.mission.mission_pk}/timeline/',
            data={
                'message': 'asset token should not write mission timeline',
                'timestamp': timezone.now().isoformat(),
            },
            **self.bearer(raw),
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(TimeLineEntry.objects.count(), timeline_count)

    def test_asset_scoped_token_writes_and_reads_asset_status(self):
        """
        A write-scoped asset token can set a status and then read it back.
        """
        asset = self.assets.create_asset(owner=self.smm.user1)
        status_value = AssetStatusValue.objects.create(name='On Scene')
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ASSET,
            asset=asset,
            can_write=True,
        )

        post_response = self.client.post(
            f'/assets/{asset.pk}/status/',
            data={'value_id': status_value.pk},
            **self.bearer(raw),
        )
        self.assertEqual(post_response.status_code, 200)

        get_response = self.client.get(f'/assets/{asset.pk}/status/', **self.bearer(raw))
        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(get_response.json()['status'], 'On Scene')

    def test_asset_scoped_token_rejects_status_read_for_other_asset(self):
        """
        An asset-scoped token cannot read status for an asset outside its scope.
        """
        asset = self.assets.create_asset(owner=self.smm.user1)
        other_asset = self.assets.create_asset(name='other asset', owner=self.smm.user1)
        raw, _token = create_api_token(
            self.smm.user1,
            scope_type=SCOPE_ASSET,
            asset=asset,
        )

        response = self.client.get(f'/assets/{other_asset.pk}/status/', **self.bearer(raw))

        self.assertEqual(response.status_code, 403)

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

        listed = self.client.get('/mission/list/', **self.bearer(raw)).json()['missions']
        self.assertEqual([row['id'] for row in listed], [int(self.mission.mission_pk)])
        writer, _ = create_api_token(
            self.smm.user1, scope_type=SCOPE_ALL_MISSIONS, organization_id=organization.org_id, can_write=True,
        )
        self.assertEqual(self.client.post('/mission/new/', {'mission_name': 'outside'}, **self.bearer(writer)).status_code, 403)

    def test_list_missions_through_organization(self):
        """Indirect access ends when the mission removes the organization."""
        organization = OrganizationFunctions(self.smm).create_organization()
        organization.add_user(user=self.smm.user2.username)
        self.mission.add_organization(organization)
        raw, _ = create_api_token(self.smm.user2)
        listed = self.client.get('/mission/list/', **self.bearer(raw)).json()['missions']
        self.assertEqual([row['id'] for row in listed], [int(self.mission.mission_pk)])
        self.assertFalse(listed[0]['admin'])
        MissionOrganization.objects.filter(organization_id=organization.org_id).update(removed=timezone.now())
        self.assertEqual(self.client.get('/mission/list/', **self.bearer(raw)).json()['missions'], [])

    def test_create_and_list_missions(self):
        """A token can discover and inspect a new mission without a session."""
        client = Client(enforce_csrf_checks=True)
        raw, _ = create_api_token(self.smm.user2, scope_type=SCOPE_ALL_MISSIONS, can_write=True)
        response = client.post('/mission/new/', {'mission_name': 'Rescue', 'mission_description': 'Coast'},
                               content_type='application/json', **self.bearer(raw))
        self.assertEqual(response.status_code, 201)
        mission = response.json()['mission']
        self.assertEqual(mission['creator'], self.smm.user2.username)
        self.assertTrue(mission['admin'])
        self.assertEqual(client.get('/mission/list/?only=active', HTTP_X_API_KEY=raw).json()['missions'], [mission])
        self.assertEqual(client.get('/mission/list/?only=closed', HTTP_X_API_KEY=raw).json()['missions'], [])
        details = client.get(f"/mission/{mission['id']}/details/", HTTP_ACCEPT='application/json', **self.bearer(raw))
        self.assertEqual(details.json()['mission'], mission)

    def test_mission_creation_validation_and_scope(self):
        """Reject invalid inputs and grants confined to an existing mission."""
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_MISSION, mission=self.mission.get_object(), can_write=True)
        self.assertEqual(self.client.get('/mission/list/', **self.bearer(raw)).status_code, 403)
        self.assertEqual(self.client.post('/mission/new/', {'mission_name': 'outside'}, **self.bearer(raw)).status_code, 403)
        writer, _ = create_api_token(self.smm.user1, can_read=False, can_write=True)
        invalid = self.client.post('/mission/new/', {}, HTTP_X_API_KEY=writer)
        self.assertEqual(invalid.status_code, 400)
        self.assertIn('mission_name', invalid.json()['errors'])
        self.assertEqual(self.client.post('/mission/new/', {'mission_name': 'Valid'}, HTTP_X_API_KEY=writer).status_code, 201)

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

    def test_unmarked_views_and_admin_reject_tokens(self):
        """
        Token grants do not grant access to session-only views or Django admin.
        """
        owner = self.smm.user1
        owner.is_staff = True
        owner.save(update_fields=['is_staff'])
        raw, _ = create_api_token(owner, can_write=True, can_admin=True)
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.get('/admin/', **self.bearer(raw)).status_code, 403)
        self.assertEqual(client.get('/', **self.bearer(raw)).status_code, 403)
        self.assertEqual(client.get('/mission/new/', **self.bearer(raw)).status_code, 403)

    def test_bearer_scheme_and_spacing(self):
        """
        Bearer scheme matching ignores case and accepts multiple spaces.
        """
        raw, _ = create_api_token(self.smm.user1)
        path = f'/mission/{self.mission.mission_pk}/details/'
        for scheme in ('bearer', 'BeArEr', 'Bearer  '):
            with self.subTest(scheme=scheme):
                response = self.client.get(path, HTTP_ACCEPT='application/json', HTTP_AUTHORIZATION=f'{scheme} {raw}')
                self.assertEqual(response.status_code, 200)

    def test_empty_credentials_rejected_with_session(self):
        """
        Empty credentials must not select the session or a lower-priority key.
        """
        self.client.force_login(self.smm.user1)
        path = f'/mission/{self.mission.mission_pk}/details/'
        raw, _ = create_api_token(self.smm.user1)
        for header in ('Bearer', 'Bearer ', 'bEaReR   '):
            with self.subTest(header=header):
                response = self.client.get(path, HTTP_AUTHORIZATION=header, HTTP_X_API_KEY=raw)
                self.assertEqual(response.status_code, 401)
        self.assertEqual(self.client.get(path, HTTP_X_API_KEY='').status_code, 401)
        self.assertEqual(self.client.get(path, {'token': ''}).status_code, 401)

    def test_read_disabled_and_inactive_owner(self):
        """
        Read access requires both a read grant and an active owner.
        """
        owner = self.smm.user1
        path = f'/mission/{self.mission.mission_pk}/details/'
        writer, _ = create_api_token(owner, can_read=False, can_write=True)
        self.assertEqual(self.client.get(path, **self.bearer(writer)).status_code, 403)
        reader, _ = create_api_token(owner)
        owner.is_active = False
        owner.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(path, **self.bearer(reader)).status_code, 401)

    def test_token_reaches_object_lookup_through_stacked_decorators(self):
        """Missing objects return 404 once the middleware recognizes the wrapped views."""
        raw, _token = create_api_token(self.smm.user1, can_write=True)
        routes = (
            ('get', '/image/0/full/'),
            ('get', '/image/0/thumbnail/'),
            ('post', '/search/0/queue/'),
            ('delete', '/search/0/queue/'),
            ('post', '/search/0/abandon/'),
            ('post', '/data/pois/0/replace/'),
            ('post', '/data/userlines/0/replace/'),
            ('post', '/data/userpolygons/0/replace/'),
        )
        for method, url in routes:
            with self.subTest(method=method, url=url):
                response = getattr(self.client, method)(url, **self.bearer(raw))
                self.assertEqual(response.status_code, 404)

    def test_assignment_status_scopes(self):
        """A token may target the mission or the asset of an active assignment."""
        asset = self.assets.create_asset(owner=self.smm.user1)
        other = self.assets.create_asset(name='Other', owner=self.smm.user1)
        mission = self.mission.get_object()
        assignment = MissionAsset.objects.create(mission=mission, asset=asset, creator=self.smm.user1)
        value = MissionAssetStatusValue.objects.create(name='Searching')
        url = f'/mission/{mission.pk}/assets/{asset.pk}/status/'
        cases = (
            (SCOPE_ASSET, {'asset': other}, True, 403),
            (SCOPE_MISSION, {'mission': self.other_mission.get_object()}, True, 403),
            (SCOPE_ASSET, {'asset': asset}, False, 403),
            (SCOPE_MISSION, {'mission': mission}, True, 200),
            (SCOPE_ASSET, {'asset': asset}, True, 200),
        )
        for scope, resource, write, expected in cases:
            with self.subTest(scope=scope, resource=resource, write=write):
                raw, _token = create_api_token(self.smm.user1, scope_type=scope, can_write=write, **resource)
                response = self.client.post(url, {'value_id': value.pk}, **self.bearer(raw))
                self.assertEqual(response.status_code, expected)
                if expected == 200:
                    response = self.client.get(url, HTTP_ACCEPT='application/json', **self.bearer(raw))
                    self.assertEqual(response.status_code, 200)
        self.assertEqual(MissionAssetStatus.objects.filter(mission_asset=assignment).count(), 2)
        assignment.removed = timezone.now()
        assignment.save(update_fields=['removed'])
        raw, _ = create_api_token(self.smm.user1, scope_type=SCOPE_ASSET, asset=asset, can_write=True)
        self.assertEqual(self.client.get(url, **self.bearer(raw)).status_code, 404)
        self.assertEqual(self.client.post(url, {'value_id': value.pk}, **self.bearer(raw)).status_code, 404)
        self.assertEqual(MissionAssetStatus.objects.filter(mission_asset=assignment).count(), 2)

    def test_asset_token_records_position_without_session(self):
        """A device can report a position using just its write-enabled asset token."""
        asset = self.assets.create_asset(owner=self.smm.user1)
        mission = self.mission.get_object()
        MissionAsset.objects.create(mission=mission, asset=asset, creator=self.smm.user1)
        raw, _token = create_api_token(
            self.smm.user1, scope_type=SCOPE_ASSET, asset=asset, can_write=True, can_read=False,
        )
        response = Client(enforce_csrf_checks=True).post(
            f'/data/assets/{asset.pk}/position/add/',
            {'lat': '-43.5', 'lon': '172.5', 'heading': '90'},
            **self.bearer(raw),
        )
        self.assertEqual(response.status_code, 200)
        position = AssetPointTime.objects.get(asset=asset, mission=mission)
        self.assertEqual(position.created_by, self.smm.user1)
        self.assertEqual(position.geo.coords, (172.5, -43.5))
        self.assertEqual(position.heading, 90)

    def test_scoped_write_and_session_csrf(self):
        """
        A valid write token authorizes the request without changing session CSRF rules.
        """
        client = Client(enforce_csrf_checks=True)
        path = f'/mission/{self.mission.mission_pk}/timeline/'
        raw, _ = create_api_token(
            self.smm.user1, scope_type=SCOPE_MISSION, mission=self.mission.get_object(), can_write=True,
        )
        data = {'message': 'scoped write'}
        self.assertEqual(client.post(path, data, **self.bearer(raw)).status_code, 200)
        client.force_login(self.smm.user1)
        self.assertEqual(client.post(path, data).status_code, 403)
