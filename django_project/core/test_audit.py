import json

from django.test import SimpleTestCase

from core.utils.audit import MASK, mask_changed_fields, mask_object_json

FIELDS = ('password',)


class TestAuditMasking(SimpleTestCase):

    def test_mask_object_json(self):
        text = json.dumps([{
            'model': 'auth.user',
            'pk': 1,
            'fields': {'username': 'user', 'password': 'plain'}
        }])
        fields = json.loads(mask_object_json(text, FIELDS))[0]['fields']
        self.assertEqual(fields, {'username': 'user', 'password': MASK})

    def test_mask_changed_fields(self):
        text = json.dumps({
            'password': ['plain', 'hash'],
            'is_staff': ['False', 'True']
        })
        self.assertEqual(
            json.loads(mask_changed_fields(text, FIELDS)),
            {'password': [MASK, MASK], 'is_staff': ['False', 'True']}
        )

    def test_nothing_to_mask(self):
        for text in (None, '', 'null', '{"is_staff": ["False", "True"]}'):
            with self.subTest(text=text):
                self.assertEqual(mask_changed_fields(text, FIELDS), text)

    def test_mask_is_idempotent(self):
        text = mask_changed_fields('{"password": ["a", "b"]}', FIELDS)
        self.assertEqual(mask_changed_fields(text, FIELDS), text)

    def test_invalid_json_is_dropped(self):
        self.assertEqual(
            mask_changed_fields("{'password': ['plain', 'x']}", FIELDS), MASK)
