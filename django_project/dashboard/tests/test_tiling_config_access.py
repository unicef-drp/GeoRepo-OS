import math
import mock
from django.urls import reverse
from rest_framework.test import force_authenticate

from dashboard.api_views.dataset import DatasetMVTTilesPreviewTilingConfig
from dashboard.api_views.tiling_config import (
    ApplyTilingConfigAPIView,
    CountriesTilingConfigAPIView,
    FetchGeoJsonPreview
)
from georepo.models import DatasetTilingConfig, DatasetViewTilingConfig
from georepo.models.dataset_tile_config import TemporaryTilingConfig
from georepo.tests.common import BaseDatasetViewTest
from georepo.tests.model_factories import UserF
from georepo.utils.permission import (
    grant_dataset_manager,
    grant_dataset_viewer,
    grant_datasetview_external_viewer,
    grant_datasetview_manager
)

CONFIGS = [{
    'zoom_level': 0,
    'admin_level_tiling_configs': [{'level': 0, 'simplify_tolerance': 1}]
}]


class TilingAccessBaseTest(BaseDatasetViewTest):

    def setUp(self):
        super().setUp()
        self.no_access = UserF.create()
        self.viewer_1 = UserF.create()
        self.viewer_4 = UserF.create()
        self.external_1 = UserF.create()
        grant_dataset_viewer(self.dataset, self.viewer_1, 1)
        grant_dataset_viewer(self.dataset, self.viewer_4, 4)
        grant_datasetview_external_viewer(
            self.dataset_view, self.external_1, 1)
        # privacy levels of entities_2 are 4, 3 and 1
        self.public_entity = self.entities_2[2]
        self.by_dataset = {'dataset_uuid': str(self.dataset.uuid)}
        self.by_view = {'view_uuid': str(self.dataset_view.uuid)}

    def get(self, view, user, params=None, **kwargs):
        request = self.factory.get('/', params or {})
        request.user = user
        force_authenticate(request, user)
        return view.as_view()(request, **kwargs)

    def set_min_privacy_level(self, level):
        self.dataset_view.min_privacy_level = level
        self.dataset_view.save(update_fields=['min_privacy_level'])


class TestTilingConfigPreviewAccess(TilingAccessBaseTest):

    def get_geojson_ids(self, user, target):
        response = self.get(FetchGeoJsonPreview, user, {
            'adm0_id': self.pak0_2.id, 'level': 1, **target})
        self.assertEqual(response.status_code, 200)
        return {feature['id'] for feature in response.data['features']}

    def test_no_access(self):
        for target in [self.by_dataset, self.by_view]:
            with self.subTest(target=target):
                self.assertEqual(self.get(
                    FetchGeoJsonPreview, self.no_access,
                    {'adm0_id': self.pak0_2.id, 'level': 1, **target}
                ).status_code, 403)
                self.assertEqual(self.get(
                    CountriesTilingConfigAPIView, self.no_access, target
                ).status_code, 403)

    def test_external_viewer_cannot_read_dataset(self):
        self.assertEqual(self.get(
            CountriesTilingConfigAPIView, self.external_1, self.by_dataset
        ).status_code, 403)

    def test_below_min_privacy_level(self):
        self.set_min_privacy_level(2)
        for user in [self.viewer_1, self.external_1]:
            self.assertEqual(self.get(
                CountriesTilingConfigAPIView, user, self.by_view
            ).status_code, 403)
        self.assertEqual(self.get(
            CountriesTilingConfigAPIView, self.viewer_4, self.by_view
        ).status_code, 200)

    def test_geojson_privacy_level(self):
        all_ids = {entity.id for entity in self.entities_2}
        public_ids = {self.public_entity.id}
        for user, target, expected in [
            (self.viewer_1, self.by_dataset, public_ids),
            (self.viewer_1, self.by_view, public_ids),
            (self.external_1, self.by_view, public_ids),
            (self.viewer_4, self.by_dataset, all_ids),
            (self.viewer_4, self.by_view, all_ids),
            (self.superuser, self.by_dataset, all_ids),
            (self.superuser, self.by_view, all_ids)
        ]:
            with self.subTest(user=user.username, target=target):
                self.assertEqual(self.get_geojson_ids(user, target), expected)

    def test_countries_privacy_level(self):
        for target in [self.by_dataset, self.by_view]:
            with self.subTest(target=target):
                params = {'adm0_id': self.pak0_2.id, **target}
                # level 0 entities have privacy level 4
                response = self.get(
                    CountriesTilingConfigAPIView, self.viewer_1, params)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(list(response.data['countries']), [])
                self.assertEqual(list(response.data['levels']), [1])
                response = self.get(
                    CountriesTilingConfigAPIView, self.viewer_4, params)
                self.assertIn(
                    self.pak0_2.id,
                    [row['id'] for row in response.data['countries']])
                self.assertEqual(list(response.data['levels']), [0, 1])


class TestPreviewTilesAccess(TilingAccessBaseTest):

    def setUp(self):
        super().setUp()
        self.session = '11111111-1111-1111-1111-111111111111'
        zoom = 7
        for level in [0, 1]:
            TemporaryTilingConfig.objects.create(
                session=self.session, zoom_level=zoom, level=level,
                simplify_tolerance=0
            )
        point = self.public_entity.geometry.point_on_surface
        size = 2 ** zoom
        lat = math.radians(point.y)
        self.tile = {
            'session': self.session,
            'z': zoom,
            'x': int((point.x + 180) / 360 * size),
            'y': int((1 - math.asinh(math.tan(lat)) / math.pi) / 2 * size)
        }

    def get_tile(self, user, **target):
        return self.get(
            DatasetMVTTilesPreviewTilingConfig, user, **self.tile, **target)

    def test_preview_tiles(self):
        restricted = self.entities_2[0].unique_code.encode()
        public = self.public_entity.unique_code.encode()
        for target in [
            {'dataset': str(self.dataset.uuid)},
            {'dataset_view': str(self.dataset_view.uuid)}
        ]:
            with self.subTest(target=target):
                self.assertEqual(
                    self.get_tile(self.no_access, **target).status_code, 403)
                response = self.get_tile(self.viewer_1, **target)
                self.assertEqual(response.status_code, 200)
                self.assertIn(public, response.content)
                self.assertNotIn(restricted, response.content)
                for user in [self.viewer_4, self.superuser]:
                    response = self.get_tile(user, **target)
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(public, response.content)
                    self.assertIn(restricted, response.content)

    def test_external_viewer(self):
        self.assertEqual(self.get_tile(
            self.external_1, dataset=str(self.dataset.uuid)
        ).status_code, 403)
        self.assertEqual(self.get_tile(
            self.external_1, dataset_view=str(self.dataset_view.uuid)
        ).status_code, 200)


@mock.patch(
    'dashboard.api_views.tiling_config.'
    'check_affected_views_from_tiling_config.delay'
)
class TestApplyTilingConfigAccess(TilingAccessBaseTest):

    def apply(self, user, object_type, obj):
        kwargs = {'object_type': object_type, 'uuid': str(obj.uuid)}
        request = self.factory.post(
            reverse('tiling-configs-apply', kwargs=kwargs),
            CONFIGS, format='json')
        request.user = user
        force_authenticate(request, user)
        return ApplyTilingConfigAPIView.as_view()(request, **kwargs)

    def get_config_ids(self, model, **filters):
        return list(model.objects.filter(
            **filters).order_by('id').values_list('id', flat=True))

    def test_apply_to_dataset(self, mock_check):
        before = self.get_config_ids(
            DatasetTilingConfig, dataset=self.dataset)
        self.assertGreater(len(before), 1)
        for user in [self.no_access, self.viewer_4, self.external_1]:
            self.assertEqual(
                self.apply(user, 'dataset', self.dataset).status_code, 403)
        self.assertEqual(before, self.get_config_ids(
            DatasetTilingConfig, dataset=self.dataset))
        mock_check.assert_not_called()
        manager = UserF.create()
        grant_dataset_manager(self.dataset, manager)
        for user in [manager, self.superuser]:
            self.assertEqual(
                self.apply(user, 'dataset', self.dataset).status_code, 204)
            self.assertEqual(1, len(self.get_config_ids(
                DatasetTilingConfig, dataset=self.dataset)))

    def test_apply_to_view(self, mock_check):
        config = DatasetViewTilingConfig.objects.create(
            dataset_view=self.dataset_view, zoom_level=3)
        for user in [self.no_access, self.viewer_4, self.external_1]:
            self.assertEqual(self.apply(
                user, 'datasetview', self.dataset_view).status_code, 403)
        self.assertEqual([config.id], self.get_config_ids(
            DatasetViewTilingConfig, dataset_view=self.dataset_view))
        manager = UserF.create()
        grant_datasetview_manager(self.dataset_view, manager)
        for user in [manager, self.superuser]:
            self.assertEqual(self.apply(
                user, 'datasetview', self.dataset_view).status_code, 204)
        self.assertNotIn(config.id, self.get_config_ids(
            DatasetViewTilingConfig, dataset_view=self.dataset_view))
