from django.http import Http404
from django.test import override_settings
from knox.models import AuthToken

from core.models.token_detail import ApiKey
from georepo.models import DatasetViewResource
from georepo.tests.common import BaseDatasetViewTest
from georepo.tests.model_factories import UserF
from georepo.utils.permission import (
    grant_dataset_viewer,
    grant_datasetview_external_viewer
)
from georepo.views.layer_test import LayerTestView


@override_settings(USE_AZURE=False)
class TestLayerTestView(BaseDatasetViewTest):

    def setUp(self):
        super().setUp()
        self.resource_1 = self.get_resource(1)
        self.resource_4 = self.get_resource(4)
        self.no_access = self.create_user()
        self.viewer_1 = self.create_user()
        self.external_1 = self.create_user()
        grant_dataset_viewer(self.dataset, self.viewer_1, 1)
        grant_datasetview_external_viewer(
            self.dataset_view, self.external_1, 1)
        self.add_api_key(self.superuser)

    def get_resource(self, privacy_level):
        return DatasetViewResource.objects.get_or_create(
            dataset_view=self.dataset_view, privacy_level=privacy_level)[0]

    def add_api_key(self, user):
        token, _ = AuthToken.objects.create(user=user)
        ApiKey.objects.create(token=token)

    def create_user(self):
        user = UserF.create()
        self.add_api_key(user)
        return user

    def get(self, user, resource_id=None):
        params = {}
        if resource_id is not None:
            params['dataset_view_resource'] = resource_id
        request = self.factory.get('/layer-test/', params)
        request.user = user
        return LayerTestView.as_view()(request)

    def assert_not_found(self, user, resource_id):
        with self.assertRaisesMessage(Http404, 'Resource is not found'):
            self.get(user, resource_id)

    def test_allowed(self):
        for user, resource in [
            (self.viewer_1, self.resource_1),
            (self.external_1, self.resource_1),
            (self.superuser, self.resource_1),
            (self.superuser, self.resource_4)
        ]:
            with self.subTest(user=user.username, resource=resource.id):
                response = self.get(user, resource.id)
                self.assertEqual(response.status_code, 200)
                self.assertIn(
                    str(resource.uuid),
                    response.context_data['vector_tiles_path'])

    def test_not_found(self):
        self.assert_not_found(self.no_access, self.resource_1.id)
        self.assert_not_found(self.superuser, 99999999)
        # resource is above the privacy level of the user
        self.assert_not_found(self.viewer_1, self.resource_4.id)
        self.assert_not_found(self.external_1, self.resource_4.id)

    def test_below_min_privacy_level(self):
        self.dataset_view.min_privacy_level = 2
        self.dataset_view.save(update_fields=['min_privacy_level'])
        self.assert_not_found(self.viewer_1, self.resource_1.id)

    def test_inactive_module(self):
        self.dataset.module.is_active = False
        self.dataset.module.save()
        self.assert_not_found(self.superuser, self.resource_1.id)

    def test_invalid_resource_id(self):
        for resource_id in [None, '', 'a', '0']:
            with self.subTest(resource_id=resource_id):
                response = self.get(self.viewer_1, resource_id)
                self.assertEqual(response.status_code, 200)
                self.assertIn('page_error', response.context_data)
                self.assertNotIn(
                    'vector_tiles_path', response.context_data)
