__author__ = 'zakki@kartoza.com'
__date__ = '31/07/23'
__copyright__ = ('Copyright 2023, Unicef')

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIRequestFactory

from dashboard.api_views.view_sync import ViewSyncFilterValue
from dashboard.api_views.views import (
    ViewFilterValue
)
from georepo.tests.model_factories import (
    UserF, DatasetF, DatasetViewF, ModuleF
)
from georepo.utils.permission import (
    grant_dataset_manager
)


class TestViewFilterValue(TestCase):

    def setUp(self) -> None:
        self.factory = APIRequestFactory()
        self.module = ModuleF.create(
            name='Admin Boundaries'
        )
        self.dataset = DatasetF.create(
            module=self.module,
            generate_adm0_default_views=True
        )
        self.superuser = UserF.create(is_superuser=True)
        self.creator = UserF.create()
        self.dataset_view_1 = DatasetViewF.create(
            dataset=self.dataset,
            created_by=self.creator
        )
        grant_dataset_manager(self.dataset_view_1.dataset, self.creator)

    def test_list_dataset(self):
        request = self.factory.get(
            reverse('view-filter-value', kwargs={'criteria': 'dataset'})
        )
        request.user = self.superuser
        list_view = ViewFilterValue.as_view()
        response = list_view(request, 'dataset')
        self.assertEquals(response.data, [self.dataset_view_1.dataset.label])

    def test_list_mode(self):
        request = self.factory.get(
            reverse('view-filter-value', kwargs={'criteria': 'mode'})
        )
        request.user = self.superuser
        list_view = ViewFilterValue.as_view()
        response = list_view(request, 'mode')
        self.assertEquals(response.data, ['Static', 'Dynamic'])

    def test_list_is_default(self):
        request = self.factory.get(
            reverse('view-filter-value', kwargs={'criteria': 'is_default'})
        )
        request.user = self.superuser
        list_view = ViewFilterValue.as_view()
        response = list_view(request, 'is_default')
        self.assertEquals(response.data, ['No', 'Yes'])

    def test_list_max_privacy(self):
        request = self.factory.get(
            reverse('view-filter-value', kwargs={'criteria': 'max_privacy'})
        )
        request.user = self.superuser
        list_view = ViewFilterValue.as_view()
        response = list_view(request, 'max_privacy')
        self.assertEquals(
            response.data,
            [self.dataset_view_1.max_privacy_level]
        )

    def test_list_min_privacy(self):
        request = self.factory.get(
            reverse('view-filter-value', kwargs={'criteria': 'min_privacy'})
        )
        request.user = self.superuser
        list_view = ViewFilterValue.as_view()
        response = list_view(request, 'min_privacy')
        self.assertEquals(
            response.data,
            [self.dataset_view_1.max_privacy_level]
        )

    def test_unknown_criteria(self):
        for url_name, view in (
            ('view-filter-value', ViewFilterValue),
            ('view-sync-filter-value', ViewSyncFilterValue),
        ):
            request = self.factory.get(
                reverse(url_name, kwargs={'criteria': 'unknown'})
            )
            request.user = self.superuser
            response = view.as_view()(request, 'unknown')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, [])

    def test_sync_list_dataset(self):
        request = self.factory.get(
            reverse('view-sync-filter-value', kwargs={'criteria': 'dataset'})
        )
        request.user = self.superuser
        response = ViewSyncFilterValue.as_view()(request, 'dataset')
        self.assertEqual(response.data, [self.dataset_view_1.dataset.label])
