from django.test import TransactionTestCase
from django.urls import reverse
from guardian.shortcuts import assign_perm
from rest_framework.test import APIRequestFactory

from dashboard.api_views.views import SQLColumnsTablesList, QueryViewCheck,\
    QueryViewPreview
from georepo.tests.model_factories import (
    UserF, GeographicalEntityF, DatasetF, DatasetViewF
)
from dashboard.models.entities_user_config import EntitiesUserConfig


class TestSqlViews(TransactionTestCase):
    def setUp(self) -> None:
        self.factory = APIRequestFactory()

    def test_query_check(self):
        query_string = (
            'select * from georepo_geographicalentity WHERE label=\'test\''
        )
        GeographicalEntityF.create()
        user = UserF.create()
        dataset = DatasetF.create()
        assign_perm('dataset_add_view', user, dataset)
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], True)

        query_string = (
            'select * geographicalentity'
        )
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], False)

        query_string = 'DROP TABLE georepo_geographicalentity'
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], False)

        query_string = 'truncate table georepo_geographicalentity'
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], False)

    def test_query_check_with_quotes(self):
        query_string = (
            "select * from georepo_geographicalentity WHERE label=\"test\""
        )
        user = UserF.create()
        dataset = DatasetF.create()
        assign_perm('dataset_add_view', user, dataset)
        GeographicalEntityF.create(
            dataset=dataset
        )
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], True)

    def test_query_check_with_go(self):
        query_string = (
            "select * from georepo_geographicalentity WHERE label='TW20_AGO'"
        )
        user = UserF.create()
        dataset = DatasetF.create()
        assign_perm('dataset_add_view', user, dataset)
        GeographicalEntityF.create(
            dataset=dataset
        )
        request = self.factory.post(
            reverse('query-view-check'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewCheck.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['valid'], True)

    def post_query(self, name, view, user, dataset, query_string):
        request = self.factory.post(
            reverse(name), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        return view.as_view()(request)

    def test_query_permission(self):
        dataset = DatasetF.create()
        dataset_view = DatasetViewF.create(dataset=dataset)
        query = 'select * from geographicalentity'
        endpoints = [
            ('query-view-check', QueryViewCheck),
            ('query-view-preview', QueryViewPreview)
        ]
        user = UserF.create()
        for name, view in endpoints:
            response = self.post_query(name, view, user, dataset, query)
            self.assertEqual(response.status_code, 403)
        # can edit the query of a view in this dataset
        assign_perm('edit_query_dataset_view', user, dataset_view)
        for name, view in endpoints:
            response = self.post_query(name, view, user, dataset, query)
            self.assertEqual(response.status_code, 200)
            response = self.post_query(
                name, view, user, DatasetF.create(), query)
            self.assertEqual(response.status_code, 403)

    def test_query_check_only_counts_dataset(self):
        user = UserF.create()
        dataset = DatasetF.create()
        assign_perm('dataset_add_view', user, dataset)
        GeographicalEntityF.create(dataset=dataset, label='a')
        GeographicalEntityF.create(dataset=DatasetF.create(), label='b')
        for query in [
            'select * from geographicalentity',
            "select * from geographicalentity where label='a' or 1=1",
            'select * from geographicalentity -- dataset_id',
            'select id, 1 as xdataset_id from geographicalentity'
        ]:
            response = self.post_query(
                'query-view-check', QueryViewCheck, user, dataset, query)
            self.assertEqual(
                response.data, {'valid': True, 'total': 1}, query)
        response = self.post_query(
            'query-view-check', QueryViewCheck, user, dataset,
            'select id from auth_user')
        self.assertEqual(response.data, {'valid': False, 'total': 0})

    def test_column_table_list(self):
        user = UserF.create()
        request = self.factory.get(
            reverse('columns-tables-list'),
        )
        request.user = user
        query_view = SQLColumnsTablesList.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)

    def test_preview_query(self):
        query_string = (
            'select * from georepo_geographicalentity WHERE label=\'test\''
        )
        GeographicalEntityF.create()
        user = UserF.create()
        dataset = DatasetF.create()
        assign_perm('dataset_add_view', user, dataset)
        request = self.factory.post(
            reverse('query-view-preview'), {
                'query_string': query_string,
                'dataset': dataset.id
            }
        )
        request.user = user
        query_view = QueryViewPreview.as_view()
        response = query_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['session'])
        self.assertTrue(
            EntitiesUserConfig.objects.filter(
                uuid=response.data['session']
            ).exists()
        )
