from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from knox.models import AuthToken
from rest_framework.test import APIClient, APIRequestFactory

from core.models.token_detail import ApiKey
from dashboard.api_views.users import UserDetail, UserPermissionDetail
from georepo.models.role import GeorepoRole
from georepo.tests.model_factories import UserF

User = get_user_model()


class TestUserDetailAccess(TestCase):

    def setUp(self) -> None:
        self.factory = APIRequestFactory()
        self.admin = UserF.create(is_superuser=True, is_staff=True)
        self.creator = self.create_user(GeorepoRole.RoleType.CREATOR)
        self.viewer = self.create_user(GeorepoRole.RoleType.VIEWER)
        self.other = self.create_user(GeorepoRole.RoleType.CREATOR)

    def create_user(self, role):
        user = UserF.create(first_name='First', last_name='Last')
        user.georeporole.type = role
        user.georeporole.save()
        return user

    def call(self, method, as_user, target=None, data=None):
        kwargs = {}
        url = reverse('user-create')
        if target:
            # the URL regex passes the id as a string
            kwargs = {'id': str(target.id)}
            url = reverse('user-detail', kwargs=kwargs)
        request = getattr(self.factory, method)(url, data, format='json')
        request.user = User.objects.get(id=as_user.id)
        return UserDetail.as_view()(request, **kwargs)

    def get_permissions(self, as_user, target):
        kwargs = {'object_type': 'module', 'id': str(target.id)}
        request = self.factory.get(
            reverse('user-permission-detail', kwargs=kwargs)
        )
        request.user = as_user
        return UserPermissionDetail.as_view()(request, **kwargs)

    def payload(self, role, is_active=True):
        return {
            'first_name': 'Changed',
            'last_name': 'Name',
            'role': role,
            'is_active': is_active
        }

    def assert_unchanged(self, user):
        current = User.objects.get(id=user.id)
        self.assertEqual(current.first_name, user.first_name)
        self.assertEqual(current.last_name, user.last_name)
        self.assertEqual(current.is_active, user.is_active)
        self.assertEqual(current.is_superuser, user.is_superuser)
        self.assertEqual(current.is_staff, user.is_staff)
        self.assertEqual(current.georeporole.type, user.georeporole.type)

    def test_create_requires_admin(self):
        for user in (self.creator, self.viewer):
            for role in ('Admin', 'Viewer'):
                with self.subTest(user=user.georeporole.type, role=role):
                    username = f'new_{user.id}_{role}'
                    response = self.call('post', user, data={
                        'username': username,
                        'email': f'{username}@example.com',
                        'password': 'password',
                        'role': role
                    })
                    self.assertEqual(response.status_code, 403)
                    self.assertFalse(
                        User.objects.filter(username=username).exists()
                    )

    def test_view_user(self):
        for user in (self.creator, self.viewer):
            with self.subTest(user=user.georeporole.type):
                response = self.call('get', user, user)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data['id'], user.id)
                response = self.call('get', user, self.other)
                self.assertEqual(response.status_code, 403)
        response = self.call('get', self.admin, self.other)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], self.other.id)

    def test_view_object_permissions(self):
        for user in (self.creator, self.viewer):
            with self.subTest(user=user.georeporole.type):
                response = self.get_permissions(user, user)
                self.assertEqual(response.status_code, 200)
                response = self.get_permissions(user, self.other)
                self.assertEqual(response.status_code, 403)
        response = self.get_permissions(self.admin, self.other)
        self.assertEqual(response.status_code, 200)

    def test_update_other_user_requires_admin(self):
        for user in (self.creator, self.viewer):
            with self.subTest(user=user.georeporole.type):
                response = self.call(
                    'put', user, self.other, self.payload('Admin', False)
                )
                self.assertEqual(response.status_code, 403)
                self.assert_unchanged(self.other)

    def test_admin_updates_other_user(self):
        response = self.call(
            'put', self.admin, self.viewer, self.payload('Admin', False)
        )
        self.assertEqual(response.status_code, 201)
        user = User.objects.get(id=self.viewer.id)
        self.assertEqual(user.first_name, 'Changed')
        self.assertEqual(user.last_name, 'Name')
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_active)

    def test_admin_downgrades_creator(self):
        with mock.patch(
            'dashboard.api_views.users.downgrade_creator_to_viewer'
        ) as mocked_downgrade:
            response = self.call(
                'put', self.admin, self.creator, self.payload('Viewer')
            )
        self.assertEqual(response.status_code, 201)
        mocked_downgrade.assert_called_once_with(self.creator)
        user = User.objects.get(id=self.creator.id)
        self.assertEqual(user.georeporole.type, GeorepoRole.RoleType.VIEWER)

    def test_update_own_name(self):
        for user, role in (
            (self.admin, 'Admin'),
            (self.creator, 'Creator'),
            (self.viewer, 'Viewer')
        ):
            with self.subTest(role=role):
                response = self.call('put', user, user, self.payload(role))
                self.assertEqual(response.status_code, 201)
                user.first_name = 'Changed'
                user.last_name = 'Name'
                self.assert_unchanged(user)

    def test_update_own_role_or_status(self):
        for user, role, new_role in (
            (self.admin, 'Admin', 'Viewer'),
            (self.creator, 'Creator', 'Admin'),
            (self.viewer, 'Viewer', 'Admin')
        ):
            for payload in (
                self.payload(new_role),
                self.payload(role, is_active=False)
            ):
                with self.subTest(role=role, payload=payload):
                    response = self.call('put', user, user, payload)
                    self.assertEqual(response.status_code, 400)
                    self.assert_unchanged(user)

    def test_non_admin_api_key_cannot_gain_admin(self):
        admins = set(
            User.objects.filter(is_superuser=True).values_list(
                'id', flat=True)
        )
        user_count = User.objects.count()
        new_user = {
            'username': 'new_admin',
            'email': 'new_admin@example.com',
            'password': 'password',
            'role': 'Admin'
        }
        for user in (self.creator, self.viewer):
            user.email = f'user_{user.id}@example.com'
            user.save()
            auth_token, key = AuthToken.objects.create(user=user)
            ApiKey.objects.create(token=auth_token, owner=user.email)
            client = APIClient()
            client.credentials(
                HTTP_AUTHORIZATION=f'Token {key}',
                HTTP_GEOREPO_USER_KEY=user.email
            )
            own_url = reverse('user-detail', kwargs={'id': user.id})
            other_url = reverse('user-detail', kwargs={'id': self.other.id})
            # the key itself is valid
            self.assertEqual(client.get(own_url).status_code, 200)
            for method, url, data, status_code in (
                ('post', reverse('user-create'), new_user, 403),
                ('post', own_url, new_user, 403),
                ('post', other_url, new_user, 403),
                ('put', own_url, self.payload('Admin'), 400),
                ('put', other_url, self.payload('Admin'), 403),
            ):
                with self.subTest(
                    role=user.georeporole.type, method=method, url=url
                ):
                    response = getattr(client, method)(
                        url, data, format='json')
                    self.assertEqual(response.status_code, status_code)
        self.assertEqual(User.objects.count(), user_count)
        self.assertEqual(
            set(
                User.objects.filter(is_superuser=True).values_list(
                    'id', flat=True)
            ),
            admins
        )
