"""Tests for parsing user supplied values"""

from django.test import SimpleTestCase

from .input_helpers import InvalidInput, get_float, get_int


class InputHelpersTestCase(SimpleTestCase):
    """JSON requests can supply values that are not strings"""

    def test_structured_values(self):
        """Lists and objects are not numbers"""
        for parser in (get_float, get_int):
            for value in ([1], {'a': 1}):
                with self.subTest(parser=parser.__name__, value=value):
                    with self.assertRaisesMessage(InvalidInput, 'size must be a'):
                        parser({'size': value}, 'size')
