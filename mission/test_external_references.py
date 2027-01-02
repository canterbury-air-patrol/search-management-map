"""
Tests for updating and deleting mission external references
"""

from .models import MissionExternalReference
from .tests import MissionBaseTestCase


class MissionExternalReferenceTestCase(MissionBaseTestCase):
    """
    References can only be changed through the mission they belong to
    """
    def setUp(self):
        """
        Create a mission with a reference
        """
        super().setUp()
        self.mission = self.missions.create_mission('with reference')
        self.reference = self.add_reference(self.mission)

    def add_reference(self, mission):
        """
        Add a reference to this mission
        """
        return MissionExternalReference.objects.create(mission=mission.get_object(), created_by=self.smm.user1, name='original')

    def check_not_found(self, mission, reference_pk):
        """
        Neither updating nor deleting finds this reference
        """
        url = f'/mission/{mission.mission_pk}/externalreferences/{reference_pk}/'
        count = MissionExternalReference.objects.count()
        self.assertEqual(self.smm.client1.post(url, {'name': 'changed'}).status_code, 404)
        self.assertEqual(self.smm.client1.delete(url).status_code, 404)
        self.assertEqual(MissionExternalReference.objects.count(), count)

    def test_update_then_delete(self):
        """
        An update replaces the reference, and the old one can't be changed again
        """
        url = f'/mission/{self.mission.mission_pk}/externalreferences/'
        self.assertEqual(self.smm.client1.post(f'{url}{self.reference.pk}/', {'name': 'changed'}).status_code, 200)
        self.reference.refresh_from_db()
        self.check_not_found(self.mission, self.reference.pk)
        replacement = MissionExternalReference.objects.get(pk=self.reference.replaced_by_id)
        self.assertEqual(replacement.name, 'changed')
        self.assertEqual(self.smm.client1.delete(f'{url}{replacement.pk}/').status_code, 200)
        self.check_not_found(self.mission, replacement.pk)

    def test_missing_reference(self):
        """
        An unknown id is not found
        """
        self.check_not_found(self.mission, 0)

    def test_reference_in_other_mission(self):
        """
        A reference can't be changed through another mission
        """
        other_mission = self.missions.create_mission('other')
        self.check_not_found(other_mission, self.reference.pk)
        self.reference.refresh_from_db()
        self.assertIsNone(self.reference.deleted_at)
        self.assertIsNone(self.reference.replaced_at)
