import mock
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIRequestFactory
from georepo.tests.model_factories import UserF
from georepo.api_views.tile import TileAPIView


class TestTileApiView(TestCase):

    def setUp(self) -> None:
        self.factory = APIRequestFactory()
        self.superuser = UserF.create(is_superuser=True)

    @mock.patch('django.core.cache.cache.get')
    @mock.patch('os.path.exists')
    @mock.patch('os.path.getsize')
    def test_fetch_tile(self, mockgetsize, mockExists, mockCache):
        kwargs = {
            'resource': 'abcdef',
            'z': 0,
            'x': 0,
            'y': 0,
        }
        mockExists.return_value = False
        mockCache.return_value = False
        request = self.factory.get(
            reverse(
                'download-vector-tile',
                kwargs=kwargs
            )
        )
        view = TileAPIView.as_view()
        response = view(request, **kwargs)
        self.assertEqual(response.status_code, 404)
        mockExists.return_value = True
        mockgetsize.return_value = 100
        with mock.patch('builtins.open', mock.mock_open(read_data=b'test')):
            response = view(request, **kwargs)
        self.assertEqual(response.status_code, 200)

    @mock.patch.object(TileAPIView, 'do_run_query')
    @mock.patch.object(TileAPIView, 'check_pending_resource_generation')
    @mock.patch.object(TileAPIView, 'get_tile_from_live_cache')
    def test_invalid_tile_params(self, mock_live_cache, mock_pending,
                                 mock_run_query):
        # tiles are being generated, so valid params run the query
        mock_live_cache.return_value = None
        mock_pending.return_value = {0: 'SELECT 1'}
        mock_run_query.return_value = b''
        params = {'resource': 'abcdef', 'z': '1', 'x': '0', 'y': '0'}
        for name in ['z', 'x', 'y']:
            with self.subTest(name=name):
                response = self.client.get(reverse(
                    'download-vector-tile',
                    kwargs={**params, name: '99999999999'}
                ))
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.json(), {'detail': f'Invalid {name}.'})
        mock_live_cache.assert_not_called()
        mock_run_query.assert_not_called()
        response = self.client.get(
            reverse('download-vector-tile', kwargs=params))
        self.assertEqual(response.status_code, 404)
        mock_run_query.assert_called_once()
