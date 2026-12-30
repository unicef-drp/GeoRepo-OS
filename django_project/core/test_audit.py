import json
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.test import SimpleTestCase, TestCase

from core.mixins.audit import AuditContentTypeMixin, AuditUserMixin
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


class AuditAdmin(AuditContentTypeMixin, AuditUserMixin):
    """Stand-in for an easyaudit admin whose changelist was not opened."""


class TestAuditAdminMixins(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create(username='audit_admin')
        self.admin = AuditAdmin()

    def test_get_user(self):
        event = SimpleNamespace(user_id=self.user.id)
        self.assertEqual(self.admin.get_user(event), self.user)

        # filled by a changelist that did not show this user
        self.admin.users_by_id = {}
        self.assertEqual(self.admin.get_user(event), self.user)

    def test_get_user_missing(self):
        for user_id in (None, self.user.id + 1000):
            with self.subTest(user_id=user_id):
                event = SimpleNamespace(user_id=user_id)
                self.assertIsNone(self.admin.get_user(event))

    def test_get_content_type(self):
        content_type = ContentType.objects.get_for_model(get_user_model())
        # filled by a changelist that did not show this content type
        self.admin.content_types_by_id = {}
        event = SimpleNamespace(content_type_id=content_type.id)
        self.assertEqual(self.admin.get_content_type(event), content_type)

    def test_get_content_type_missing(self):
        event = SimpleNamespace(content_type_id=0)
        self.assertIsNone(self.admin.get_content_type(event))
