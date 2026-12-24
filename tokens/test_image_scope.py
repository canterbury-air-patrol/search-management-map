"""Tests for token scope enforcement on image downloads and aggregates."""
# pylint: disable=duplicate-code

from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.gis.geos import Point
from django.test import TestCase
from django.utils import timezone

from assets.tests import AssetsHelpers
from images.models import GeoImage
from mission.models import MissionOrganization
from mission.tests import MissionFunctions
from organization.tests import OrganizationFunctions
from smm.tests import SMMTestUsers

from .models import SCOPE_ALL_ASSETS, SCOPE_ALL_MISSIONS, SCOPE_ASSET, SCOPE_MISSION, SCOPE_ORGANIZATION
from .test_helpers import create_api_token


class TokenImageScopeTestCase(TestCase):
    """Tests for token access to images across missions."""

    def setUp(self):
        self.smm = SMMTestUsers()
        missions = MissionFunctions(self.smm)
        self.mission = missions.create_mission('token image mission')
        self.other = missions.create_mission('other image mission')
        self.org = OrganizationFunctions(self.smm).create_organization()
        self.mission.add_organization(self.org)

    def bearer(self, scope=SCOPE_ALL_MISSIONS, **fields):
        """Create a token and return its authentication header."""
        raw, _ = create_api_token(self.smm.user1, scope_type=scope, **fields)
        return {'HTTP_AUTHORIZATION': f'Bearer {raw}'}

    def aggregate_urls(self):
        """Return cross-mission image aggregate URLs."""
        for group in ('all', 'current'):
            for kind in ('all', 'important'):
                yield f'/mission/{group}/image/list/{kind}/'

    def test_restricted_tokens_reject_aggregate_reads(self):
        """Resource scopes, asset scopes and tokens without read access are forbidden."""
        for scope, fields in (
            (SCOPE_MISSION, {'mission': self.mission.get_object()}),
            (SCOPE_ASSET, {'asset': AssetsHelpers(self.smm).create_asset()}),
            (SCOPE_ALL_ASSETS, {}),
            (SCOPE_ORGANIZATION, {'organization_id': self.org.org_id}),
            (SCOPE_ALL_MISSIONS, {'can_read': False, 'can_write': True}),
        ):
            headers = self.bearer(scope, **fields)
            for url in self.aggregate_urls():
                with self.subTest(scope=scope, url=url):
                    self.assertEqual(self.client.get(url, **headers).status_code, 403)

    def add_image(self, mission, priority=True):
        """Return the GeoJSON identifier of a new image."""
        image = GeoImage.objects.create(
            geo=Point(172, -43), description='test', original_format='jpeg', priority=priority,
            created_by=self.smm.user1, mission=mission.get_object(),
        )
        return str(image.pk)

    def image_ids(self, url, **headers):
        """Read image identifiers from a successful response."""
        response = self.client.get(url, **headers)
        self.assertEqual(response.status_code, 200)
        return [feature['properties']['pk'] for feature in response.json()['features']]

    def test_downloads_require_matching_mission_and_membership(self):
        """Use isolated files so a test image ID cannot overwrite an upload."""
        image_id = self.add_image(self.mission)
        mission = self.mission.get_object()
        allowed = self.bearer(SCOPE_MISSION, mission=mission)
        other = self.bearer(SCOPE_MISSION, mission=self.other.get_object())
        outsider, _ = create_api_token(self.smm.user2, scope_type=SCOPE_MISSION, mission=mission)
        with TemporaryDirectory() as directory, chdir(directory):
            for kind in ('full', 'thumbnail'):
                path = Path('images', kind, f'{image_id}.data')
                path.parent.mkdir(parents=True)
                path.write_bytes(kind.encode())
                url = f'/image/{image_id}/{kind}/'
                with self.subTest(kind=kind):
                    self.assertEqual(self.client.get(url, **other).status_code, 403)
                    self.assertEqual(self.client.get(url, HTTP_X_API_KEY=outsider).status_code, 404)
                    for response in (self.client.get(url, **allowed), self.smm.client1.get(url)):
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(b''.join(response.streaming_content), kind.encode())

    def test_organization_token_only_reads_actively_linked_missions(self):
        """Other memberships and removed links cannot expand the token's scope."""
        allowed = self.add_image(self.mission)
        self.other.add_organization(OrganizationFunctions(self.smm).create_organization('other'))
        self.add_image(self.other)
        headers = self.bearer(organization_id=self.org.org_id)
        for url in self.aggregate_urls():
            with self.subTest(url=url):
                self.assertEqual(self.image_ids(url, **headers), [allowed])

        MissionOrganization.objects.filter(organization_id=self.org.org_id).update(removed=timezone.now())
        for url in self.aggregate_urls():
            with self.subTest(url=url, removed=True):
                self.assertEqual(self.image_ids(url, **headers), [])

    def test_unqualified_token_and_session_respect_image_filters(self):
        """Priority and mission status apply equally to sessions and unrestricted mission tokens."""
        important = self.add_image(self.mission)
        ordinary = self.add_image(self.mission, priority=False)
        archived = self.add_image(self.other)
        closed = self.other.get_object()
        closed.closed = timezone.now()
        closed.save()
        for headers in (self.bearer(), {}):
            if not headers:
                self.client.force_login(self.smm.user1)
            for url in self.aggregate_urls():
                with self.subTest(url=url, token=bool(headers)):
                    expected = [important]
                    if url.endswith('/all/'):
                        expected.append(ordinary)
                    if url.startswith('/mission/all/'):
                        expected.append(archived)
                    self.assertCountEqual(self.image_ids(url, **headers), expected)
