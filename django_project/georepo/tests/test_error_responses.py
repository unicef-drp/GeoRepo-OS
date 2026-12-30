import uuid
import mock
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.db.utils import (
    DataError, IntegrityError, OperationalError, ProgrammingError
)
from django.http import Http404
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from core.celery import task_failure_handler
from core.utils.errors import (
    UNEXPECTED_ERROR_MESSAGE,
    get_public_error_message
)
from dashboard.api_views.dataset import DatasetMVTTiles
from dashboard.api_views.logs import CheckDjangoStorageUsage
from dashboard.api_views.tiling_config import (
    CountriesTilingConfigAPIView,
    FetchGeoJsonPreview
)
from georepo.api_views.entity_view import (
    ViewEntityBatchGeocoding,
    ViewFindEntityFuzzySearch
)
from georepo.models import SearchIdRequest
from georepo.models.background_task import BackgroundTask
from georepo.models.base_task_request import ERROR, PENDING
from georepo.models.geocoding_request import GeocodingRequest
from georepo.tasks.search_id import process_search_id_request
from georepo.tests.common import BaseDatasetViewTest
from georepo.utils.custom_exception_handler import custom_exception_handler

SQL_ERROR = (
    'relation "secret_table" does not exist\n'
    'LINE 1: SELECT id FROM secret_table'
)


class TestCustomExceptionHandler(SimpleTestCase):

    def handle(self, exc):
        return custom_exception_handler(exc, {})

    def test_hide_unexpected_errors(self):
        for exc_class in [
            ProgrammingError, DataError, IntegrityError, OperationalError,
            RuntimeError, APIException
        ]:
            with self.subTest(exc_class=exc_class.__name__):
                with self.assertLogs(
                    'georepo.utils.custom_exception_handler', 'ERROR'
                ) as logs:
                    response = self.handle(exc_class(SQL_ERROR))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.data, {'detail': UNEXPECTED_ERROR_MESSAGE})
                # the full message must still be in the log
                self.assertIn('secret_table', '\n'.join(logs.output))

    def test_keep_expected_errors(self):
        response = self.handle(DjangoValidationError('Invalid name'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('Invalid name', response.data['detail'])
        response = self.handle(ValidationError({'detail': 'Invalid page.'}))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['detail'], 'Invalid page.')
        self.assertEqual(self.handle(Http404()).status_code, 404)

    def test_get_public_error_message(self):
        self.assertEqual(
            get_public_error_message(ValueError('Missing headers')),
            'Missing headers'
        )
        self.assertEqual(
            get_public_error_message(DataError(SQL_ERROR)),
            UNEXPECTED_ERROR_MESSAGE
        )
        wrapped = RuntimeError(SQL_ERROR)
        wrapped.__cause__ = ProgrammingError(SQL_ERROR)
        self.assertEqual(
            get_public_error_message(wrapped), UNEXPECTED_ERROR_MESSAGE)


class FailingSqlView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 'a'::integer AS secret_column")


class TestErrorResponses(BaseDatasetViewTest):

    def get(self, view, params=None, **kwargs):
        request = self.factory.get('/', params or {})
        request.user = self.superuser
        return view.as_view()(request, **kwargs)

    def assert_invalid(self, response, name):
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'detail': f'Invalid {name}.'})

    def test_database_error(self):
        response = self.get(FailingSqlView)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'detail': UNEXPECTED_ERROR_MESSAGE})

    def test_tile_params(self):
        params = {
            'dataset': str(self.dataset.uuid),
            'level': '0',
            'revised_entity': str(uuid.uuid4()),
            'z': '1', 'x': '0', 'y': '0'
        }
        self.assertEqual(
            self.get(DatasetMVTTiles, **params).status_code, 404)
        for name in ['z', 'x', 'y', 'level']:
            with self.subTest(name=name):
                self.assert_invalid(
                    self.get(
                        DatasetMVTTiles, **{**params, name: '99999999999'}),
                    name
                )
        params = {
            'dataset': str(self.dataset.uuid),
            'revision': '99999999999',
            'boundary_type': 'x',
            'z': '1', 'x': '0', 'y': '0'
        }
        self.assert_invalid(self.get(DatasetMVTTiles, **params), 'revision')

    def test_fuzzy_search_paging(self):
        kwargs = {
            'uuid': str(self.dataset_view.uuid),
            'search_text': 'pakistan'
        }
        for name, value in [
            ('page', '-1'), ('page', '0'), ('page', 'a'),
            ('page', '99999999999'), ('page_size', '0'), ('page_size', 'a')
        ]:
            with self.subTest(name=name, value=value):
                self.assert_invalid(
                    self.get(
                        ViewFindEntityFuzzySearch, {name: value}, **kwargs),
                    name
                )
        response = self.get(ViewFindEntityFuzzySearch, {'page': 1}, **kwargs)
        self.assertEqual(response.status_code, 200)

    def test_tiling_config_preview(self):
        dataset_uuid = str(self.dataset.uuid)
        self.assert_invalid(
            self.get(
                FetchGeoJsonPreview,
                {'dataset_uuid': dataset_uuid, 'level': '1'}),
            'adm0_id'
        )
        self.assert_invalid(
            self.get(
                FetchGeoJsonPreview,
                {'dataset_uuid': dataset_uuid, 'adm0_id': '1'}),
            'level'
        )
        self.assert_invalid(
            self.get(
                CountriesTilingConfigAPIView,
                {'dataset_uuid': dataset_uuid, 'adm0_id': 'a'}),
            'adm0_id'
        )

    def test_storage_check(self):
        self.superuser.is_staff = True
        with mock.patch.object(
            CheckDjangoStorageUsage, 'check_storage',
            side_effect=ProgrammingError(SQL_ERROR)
        ):
            response = self.get(CheckDjangoStorageUsage)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data, {'message': UNEXPECTED_ERROR_MESSAGE})

    def test_geocoding_upload(self):
        kwargs = {
            'uuid': str(self.dataset_view.uuid),
            'spatial_query': 'ST_Intersects',
            'distance': 0,
            'admin_level': 0,
            'id_type': 'ucode'
        }
        request = self.factory.post(
            reverse('v1:batch-geocoding', kwargs=kwargs),
            data={'file': SimpleUploadedFile(
                'points.geojson',
                b'{"type": "FeatureCollection", "features": [{'
                b'"type": "Feature", "properties": {}, "geometry": '
                b'{"type": "Point", "coordinates": [70, 30]}}]}'
            )}
        )
        request.user = self.superuser
        with mock.patch.object(
            GeocodingRequest.objects, 'create',
            side_effect=DataError(SQL_ERROR)
        ):
            response = ViewEntityBatchGeocoding.as_view()(request, **kwargs)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            response.data, {'detail': 'Unable to save the file.'})

    def run_search_id(self, exc):
        id_request = SearchIdRequest.objects.create(
            status=PENDING,
            submitted_on=timezone.now(),
            submitted_by=self.superuser,
            parameters=f'({self.dataset_view.id},)',
            input_id_type=self.pCode.name,
            output_id_type='ucode',
            input=['PAK']
        )
        with mock.patch(
            'georepo.tasks.search_id.do_search_id', side_effect=exc
        ):
            process_search_id_request(id_request.id)
        id_request.refresh_from_db()
        self.assertEqual(id_request.status, ERROR)
        return id_request.errors

    def test_background_task_errors(self):
        self.assertEqual(
            self.run_search_id(ProgrammingError(SQL_ERROR)),
            UNEXPECTED_ERROR_MESSAGE
        )
        self.assertEqual(
            self.run_search_id(ValueError('Invalid input')), 'Invalid input')

    def test_celery_failure_handler(self):
        sender = mock.Mock()
        sender.name = 'test_task'
        task_failure_handler(
            sender, task_id='1', args=(), exception=DataError(SQL_ERROR))
        self.assertEqual(
            BackgroundTask.objects.get(task_id='1').errors,
            UNEXPECTED_ERROR_MESSAGE
        )
