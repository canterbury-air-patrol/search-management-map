"""Protocol and compatibility checks for JSON API failures."""

import json

from django.http import JsonResponse
from django.test import TestCase

from mission.tests import MissionFunctions
from smm.tests import SMMTestUsers

from .errors import api_error
from .models import APIToken
from .test_helpers import create_api_token


class ErrorTests(TestCase):
    """Preserve HTTP semantics across the management and protected endpoints."""

    @classmethod
    def setUpTestData(cls):
        cls.users = SMMTestUsers()
        cls.raw, cls.reader = create_api_token(cls.users.user1)

    def check_error(self, response, status, code):
        """Messages are human-readable and credential-free."""
        self.assertEqual(response.status_code, status)
        data = response.json()
        self.assertEqual(data['code'], code)
        self.assertTrue(data['message'])
        self.assertEqual(data['message'], data['error'])
        self.assertNotIn(self.raw.encode(), response.content)

    def test_api_errors(self):
        """Keep challenges and avoid returning a Django error page."""
        invalid = self.client.get('/assets/', HTTP_X_API_KEY=self.raw + 'x')
        self.check_error(invalid, 401, 'unauthorized')
        self.assertEqual(invalid['WWW-Authenticate'], 'Bearer')
        self.check_error(self.client.get('/tokens/', HTTP_X_API_KEY=self.raw), 403, 'forbidden')
        self.check_error(self.client.get('/image/0/full/', HTTP_X_API_KEY=self.raw), 404, 'not_found')
        self.assertEqual(self.client.get('/tokens/').status_code, 302)

    def test_invalid_timeline_order(self):
        """Keep the timeline's legacy identifier and human-readable message."""
        mission = MissionFunctions(self.users).create_mission('token timeline')
        response = self.client.get(
            f'/mission/{mission.mission_pk}/timeline/',
            {'order': 'sideways'},
            HTTP_ACCEPT='application/json',
            HTTP_X_API_KEY=self.raw,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json(), {
            'code': 'bad_request',
            'error': 'invalid_timeline_order',
            'message': 'Invalid timeline order',
        })

    def test_management(self):
        """Validation and retry errors retain legacy messages."""
        client = self.users.client1
        method = client.put('/tokens/')
        self.check_error(method, 405, 'method_not_allowed')
        self.assertIn('POST', method['Allow'])
        self.check_error(client.post('/tokens/', {'name': self.raw}), 400, 'bad_request')
        fields = {'scope_type': 'global', 'name': 'original'}
        key = {'HTTP_IDEMPOTENCY_KEY': 'one'}
        first = client.post('/tokens/', fields, **key).json()
        self.check_error(client.post('/tokens/', dict(fields, name=self.raw), **key), 409, 'conflict')
        APIToken.objects.get(pk=first['id']).delete()
        self.check_error(client.post('/tokens/', fields, **key), 410, 'gone')

    def test_redaction(self):
        """A validation message containing a token must not reflect it."""
        response = JsonResponse({'error': self.raw, 'errors': {'name': [self.raw]}}, status=400)
        response['Content-Length'] = str(len(response.content))
        response = api_error(response)
        self.assertNotIn('Content-Length', response)
        self.assertNotIn(self.raw.encode(), response.content)
        self.assertEqual(json.loads(response.content)['errors']['name'], ['[redacted]'])
